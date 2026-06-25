"""
快手创作者平台 — 登录 & Session 管理

功能：
- 扫码登录快手创作者平台 (cp.kuaishou.com)
- Session 持久化（cookies + auth_state）
- 多账号支持（独立 session 目录）
- 登录态有效性检查
- 复用 utils.launch_browser() 反检测方案
"""

import asyncio
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILL_ROOT = Path(__file__).parent.parent
DATA_HOME = Path(os.environ.get("DOUYIN_AGENT_HOME", Path.home() / ".douyin-agent"))
SESSIONS_DIR = DATA_HOME / "sessions"

from .utils import log, get_stealth_js, CHROME_VERSION, cleanup_temp_files

KUAISHOU_CREATOR_URL = "https://cp.kuaishou.com/article/publish/video"
KUAISHOU_HOME_URL = "https://cp.kuaishou.com"

# 快手认证 Cookie 名称（用于登录态验证）
KUAISHOU_AUTH_COOKIES = [
    "userId", "kuaishou.server.web_st", "kuaishou.server.web_ph",
    "kpf", "kpn", "clientid", "did",
]


# ============================================================
# 1. 多账号 Session 管理
# ============================================================

def get_session_dir(account_id: str, platform: str = "kuaishou") -> Path:
    """获取指定账号的 session 存储目录（带平台前缀，避免与抖音混淆）"""
    dir_path = SESSIONS_DIR / f"{platform}_{account_id}"
    dir_path.mkdir(parents=True, exist_ok=True)
    return dir_path


def list_accounts(platform: str = "kuaishou") -> list[str]:
    """列出所有已登录过的账号"""
    if not SESSIONS_DIR.exists():
        return []
    prefix = f"{platform}_"
    accounts = []
    for d in SESSIONS_DIR.iterdir():
        if d.is_dir() and d.name.startswith(prefix) and (d / "cookies.json").exists():
            accounts.append(d.name[len(prefix):])  # 去掉平台前缀
    return accounts


def check_session_valid(account_id: str = "default") -> bool:
    """快速检查 session 文件是否存在且非空"""
    cookies_file = get_session_dir(account_id) / "cookies.json"
    if not cookies_file.exists():
        return False
    try:
        data = json.loads(cookies_file.read_text(encoding="utf-8"))
        return len(data) > 0 and isinstance(data, list)
    except (json.JSONDecodeError, OSError):
        return False


# ============================================================
# 2. 扫码登录流程
# ============================================================

async def do_login(account_id: str = "default", timeout: int = 120) -> dict:
    """
    执行快手扫码登录

    流程：
    1. 启动反检测浏览器
    2. 打开快手创作者平台
    3. 等待用户扫描二维码（快手 App）
    4. 验证登录成功
    5. 持久化 cookies 和状态
    """
    from playwright.async_api import async_playwright
    from .utils import launch_browser

    session_dir = get_session_dir(account_id)

    async with async_playwright() as p:
        browser, context = await launch_browser(p, headless=False)
        page = await context.new_page()

        try:
            log.info("正在打开快手创作者平台...")
            await page.goto(KUAISHOU_HOME_URL, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

            screenshot_path = SKILL_ROOT / ".temp" / f"ks_login_{account_id}_before.png"
            await page.screenshot(path=str(screenshot_path), full_page=False)
            log.debug(f"登录前截图: {screenshot_path}")

            # 直接导航到创作者平台的发布页，未登录时会自动重定向到 passport 登录页
            log.info("正在打开快手创作者平台登录页...")
            await page.goto(KUAISHOU_HOME_URL, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

            screenshot_path = SKILL_ROOT / ".temp" / f"ks_login_{account_id}_before.png"
            await page.screenshot(path=str(screenshot_path), full_page=False)
            log.debug(f"登录前截图: {screenshot_path}")

            current_url = page.url
            if "passport.kuaishou.com" in current_url or "login" in current_url.lower().split("?")[0]:
                log.info(f"当前在登录页，进入扫码等待...")
            else:
                # 在创作者首页，尝试判断是否已登录
                logged_in = await _check_login_success(page)
                if logged_in:
                    log.info("检测到已登录状态！")
                else:
                    log.info("未登录，尝试点击登录按钮...")
                    login_triggers = [
                        'text="登录"',
                        'a:has-text("登录")',
                        'button:has-text("登录")',
                        '[class*="login-btn"]',
                        '[class*="sign-in"]',
                    ]
                    for sel in login_triggers:
                        try:
                            el = await page.query_selector(sel)
                            if el and await el.is_visible():
                                await el.click()
                                await asyncio.sleep(2)
                                log.info(f"已点击登录按钮: {sel}")
                                break
                        except Exception:
                            continue
                    await asyncio.sleep(2)

            # 等待二维码或自动登录完成
            if current_url and ("passport.kuaishou.com" in current_url or "login" in current_url.lower().split("?")[0]):
                qr_detected = False
                start_time = asyncio.get_event_loop().time()

                while True:
                    elapsed = asyncio.get_event_loop().time() - start_time
                    if elapsed > timeout:
                        to_path = SKILL_ROOT / ".temp" / f"ks_login_{account_id}_timeout.png"
                        await page.screenshot(path=str(to_path))
                        return {
                            "success": False,
                            "error_code": "LOGIN_TIMEOUT",
                            "message": (
                                f"快手登录超时（{timeout}s）。请确认：\n"
                                "1. 二维码已弹出\n"
                                "2. 使用快手 App 扫码\n"
                                "3. 网络连接正常"
                            ),
                            "screenshot": str(to_path),
                        }

                    # 检查登录成功
                    if await _check_login_success(page):
                        log.info("快手登录成功！")
                        break

                    # 检测二维码
                    try:
                        qr_selectors = [
                            '[class*="qrcode"] canvas',
                            '[class*="qr-code"] canvas',
                            'img[src*="qr"]',
                            '[class*="login"] canvas',
                            'canvas[class*="qr"]',
                            '[id*="qrCode"]',
                        ]
                        for qr_sel in qr_selectors:
                            qr_el = await page.query_selector(qr_sel)
                            if qr_el and await qr_el.is_visible():
                                if not qr_detected:
                                    qr_detected = True
                                    log.info("快手二维码已出现，请用快手 App 扫码...")
                                    qr_ss = SKILL_ROOT / ".temp" / f"ks_qr_{account_id}.png"
                                    await page.screenshot(path=str(qr_ss))
                                break
                    except Exception:
                        pass

                    await asyncio.sleep(2)

            # 登录成功后保存 session
            await asyncio.sleep(3)
            success_ss = SKILL_ROOT / ".temp" / f"ks_login_{account_id}_success.png"
            await page.screenshot(path=str(success_ss))

            cookies = await context.cookies()
            state = {
                "platform": "kuaishou",
                "logged_in_at": datetime.now(timezone.utc).isoformat(),
                "url": page.url,
                "title": await page.title(),
                "cookie_count": len(cookies),
            }

            with open(session_dir / "cookies.json", "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            with open(session_dir / "state.json", "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)

            user_info = await _extract_user_info(page)

            return {
                "success": True,
                "platform": "kuaishou",
                "account_id": account_id,
                "message": f"快手登录成功！账号: {user_info.get('nickname', '未知')}",
                "user_info": user_info,
                "cookies_saved": len(cookies),
                "screenshot": str(success_ss),
            }

        except Exception as e:
            err_ss = SKILL_ROOT / ".temp" / f"ks_login_{account_id}_error.png"
            try:
                await page.screenshot(path=str(err_ss))
            except Exception:
                pass
            log.error(f"快手登录异常: {e}")
            return {
                "success": False,
                "error_code": "LOGIN_ERROR",
                "message": f"快手登录过程出错: {e}",
                "screenshot": str(err_ss) if Path(err_ss).exists() else None,
            }
        finally:
            await browser.close()


async def _check_login_success(page) -> bool:
    """验证快手页面是否处于已登录状态（严格模式）"""

    # 0. URL 域名检测：如果在登录域名上，必然未登录
    try:
        current_url = page.url
        if "passport.kuaishou.com" in current_url or "login" in current_url.lower().split("?")[0].split("#")[0]:
            log.debug(f"快手：当前在登录页面 ({current_url})，判定为未登录")
            return False
    except Exception:
        pass

    # 负向检测：登录弹窗/表单可见 = 未登录
    login_indicators = [
        '[class*="login-modal"]',
        '[class*="login-dialog"]',
        '[class*="sign-in-dialog"]',
        'input[placeholder*="手机号"]',
        'input[placeholder*="验证码"]',
        'text="扫码登录"',
        'text="手机号登录"',
        'text="密码登录"',
        '[class*="login-tab"]',
        '[class*="passport"]',
    ]
    for sel in login_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"快手：检测到未登录元素: {sel}")
                return False
        except Exception:
            continue

    # 正向检测：已登录标志
    positive_indicators = [
        '[class*="avatar"] img[src]',
        '[class*="user-avatar"]',
        'text="发布作品"',
        'text="发布视频"',
        '[class*="upload-btn"]',
        '[class*="creator-header"]',
        '[class*="nav-user"]',
    ]
    for sel in positive_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"快手：检测到已登录元素: {sel}")
                return True
        except Exception:
            continue

    # Cookie 兜底验证（严格模式）：必须同时拥有核心认证 token
    CORE_AUTH_COOKIES = {"kuaishou.server.web_st", "userId"}
    try:
        cookies = await page.context.cookies()
        cookie_names = {c["name"] for c in cookies}
        if CORE_AUTH_COOKIES.issubset(cookie_names):
            log.debug(f"快手 Cookie 严格验证通过: 核心认证 cookie 齐全")
            return True
        else:
            missing = CORE_AUTH_COOKIES - cookie_names
            log.debug(f"快手 Cookie 验证失败: 缺少核心认证 cookie {missing}，当前 cookies: {sorted(cookie_names)}")
    except Exception as e:
        log.warning(f"快手 Cookie 验证异常: {e}")

    return False


async def _extract_user_info(page) -> dict:
    """尝试从页面提取用户信息"""
    info = {}
    for sel in ['[class*="nickname"]', '[class*="username"]', '[class*="user-name"]']:
        try:
            el = await page.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if text and len(text) < 50:
                    info["nickname"] = text
                    break
        except Exception:
            continue
    info["login_url"] = page.url
    info["login_time"] = datetime.now(timezone.utc).isoformat()
    return info


# ============================================================
# 3. 带 Session 的浏览器上下文（供 kuaishou_upload 复用）
# ============================================================

async def create_context_with_session(playwright_instance, account_id: str = "default", headless: bool = False):
    """
    创建带快手登录态的浏览器上下文

    Returns:
        (browser, context) 或 (None, error_dict)
    """
    from .utils import launch_browser

    session_dir = get_session_dir(account_id)
    cookies_file = session_dir / "cookies.json"

    if not cookies_file.exists():
        return None, {
            "success": False,
            "error_code": "NO_SESSION",
            "message": (
                f"快手账号 '{account_id}' 未登录。请先执行:\n"
                f"  python scripts/kuaishou_auth.py login --account {account_id}\n"
                "或在对话中说'扫码登录快手'"
            ),
        }

    try:
        cookies = json.loads(cookies_file.read_text(encoding="utf-8"))
        if not cookies:
            cookies_file.unlink()
            return None, {
                "success": False,
                "error_code": "EMPTY_SESSION",
                "message": f"快手账号 '{account_id}' 的登录数据为空，需要重新扫码登录。",
            }
    except (json.JSONDecodeError, OSError) as e:
        return None, {
            "success": False,
            "error_code": "CORRUPTED_SESSION",
            "message": f"快手登录数据损坏（{e}），需重新扫码登录。",
        }

    browser, context = await launch_browser(playwright_instance, headless=headless)
    await context.add_cookies(cookies)
    return browser, context


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="快手创作者平台登录管理")
    sub = parser.add_subparsers(dest="action")

    p_login = sub.add_parser("login", help="扫码登录快手")
    p_login.add_argument("--account", default="default", help="账号标识")

    sub.add_parser("list", help="列出已登录账号")

    p_check = sub.add_parser("check", help="检查登录态")
    p_check.add_argument("--account", default="default")

    args = parser.parse_args()

    if args.action == "login":
        result = await do_login(args.account)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.action == "list":
        accounts = list_accounts()
        if accounts:
            print("\n快手已登录账号:")
            for a in accounts:
                print(f"  * {a}")
        else:
            print("暂无已登录的快手账号。运行 python scripts/kuaishou_auth.py login 开始使用。")
    elif args.action == "check":
        valid = check_session_valid(args.account)
        print(f"快手账号 '{args.account}' 登录状态: {'有效' if valid else '无效或不存在'}")
    else:
        parser.print_help()


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
