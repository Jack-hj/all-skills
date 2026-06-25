"""
微信视频号创作者平台 — 登录 & Session 管理

功能：
- 微信扫码登录视频号创作者中心 (channels.weixin.qq.com)
- Session 持久化（cookies + auth_state）
- 多账号支持（独立 session 目录）
- 登录态有效性检查

注意事项：
- 视频号登录必须使用微信 App 扫码（无法用手机号密码登录）
- 微信登录会话有效期较短（7-30天），需要定期重新扫码
- 需要微信账号已开通视频号功能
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

CHANNELS_HOME_URL = "https://channels.weixin.qq.com"
CHANNELS_UPLOAD_URL = "https://channels.weixin.qq.com/platform/post/create"

# 视频号认证 Cookie 名称
CHANNELS_AUTH_COOKIES = [
    "pass_ticket", "pac_uid", "uin", "skey",
    "wx_header", "wxuin", "has_wxa",
]


# ============================================================
# 1. 多账号 Session 管理
# ============================================================

def get_session_dir(account_id: str, platform: str = "channels") -> Path:
    """获取指定账号的 session 存储目录"""
    dir_path = SESSIONS_DIR / f"{platform}_{account_id}"
    dir_path.mkdir(parents=True, exist_ok=True)
    return dir_path


def list_accounts(platform: str = "channels") -> list:
    """列出所有已登录过的视频号账号"""
    if not SESSIONS_DIR.exists():
        return []
    prefix = f"{platform}_"
    accounts = []
    for d in SESSIONS_DIR.iterdir():
        if d.is_dir() and d.name.startswith(prefix) and (d / "cookies.json").exists():
            accounts.append(d.name[len(prefix):])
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
# 2. 微信扫码登录流程
# ============================================================

async def do_login(account_id: str = "default", timeout: int = 120) -> dict:
    """
    执行微信视频号扫码登录

    流程：
    1. 启动反检测浏览器
    2. 打开视频号创作者中心
    3. 等待用户用微信 App 扫码
    4. 验证登录成功
    5. 持久化 session

    重要：必须使用微信 App 扫描显示的二维码，不支持其他方式登录
    """
    from playwright.async_api import async_playwright
    from .utils import launch_browser

    session_dir = get_session_dir(account_id)

    async with async_playwright() as p:
        browser, context = await launch_browser(p, headless=False)
        page = await context.new_page()

        try:
            log.info("正在打开微信视频号创作者中心...")
            await page.goto(CHANNELS_HOME_URL, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

            screenshot_path = SKILL_ROOT / ".temp" / f"wx_login_{account_id}_before.png"
            await page.screenshot(path=str(screenshot_path), full_page=False)
            log.debug(f"视频号登录前截图: {screenshot_path}")

            current_url = page.url

            # 检查是否已登录
            if await _check_login_success(page):
                log.info("视频号：检测到已登录状态！")
            else:
                # 视频号会自动跳到扫码页，无需额外操作
                log.info("视频号：等待扫码页面加载...")
                await asyncio.sleep(2)

            # 等待二维码出现或自动登录完成
            qr_detected = False
            start_time = asyncio.get_event_loop().time()

            while True:
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    to_path = SKILL_ROOT / ".temp" / f"wx_login_{account_id}_timeout.png"
                    await page.screenshot(path=str(to_path))
                    return {
                        "success": False,
                        "error_code": "LOGIN_TIMEOUT",
                        "message": (
                            f"视频号登录超时（{timeout}s）。请确认：\n"
                            "1. 微信二维码已显示在浏览器中\n"
                            "2. 使用微信 App 扫码（非快手、抖音等）\n"
                            "3. 手机上已完成确认授权\n"
                            "4. 网络连接正常\n\n"
                            "⚠️ 注意：必须使用与视频号绑定的微信账号扫码"
                        ),
                        "screenshot": str(to_path),
                    }

                # 检查登录成功
                if await _check_login_success(page):
                    log.info("微信视频号登录成功！")
                    break

                # 检测二维码
                try:
                    qr_selectors = [
                        '[class*="login-qrcode"] img',
                        '[class*="qrcode"] img',
                        'img[src*="qrcode"]',
                        'img.qrcode',
                        '[class*="login"] img[src]',
                        'canvas',
                    ]
                    for qr_sel in qr_selectors:
                        qr_el = await page.query_selector(qr_sel)
                        if qr_el and await qr_el.is_visible():
                            if not qr_detected:
                                qr_detected = True
                                log.info("视频号二维码已出现，请用微信 App 扫码...")
                                qr_ss = SKILL_ROOT / ".temp" / f"wx_qr_{account_id}.png"
                                await page.screenshot(path=str(qr_ss))
                                log.info(f"二维码截图: {qr_ss}")
                            break
                except Exception:
                    pass

                await asyncio.sleep(2)

            # 登录成功后保存 session
            await asyncio.sleep(3)
            success_ss = SKILL_ROOT / ".temp" / f"wx_login_{account_id}_success.png"
            await page.screenshot(path=str(success_ss))

            cookies = await context.cookies()
            state = {
                "platform": "channels",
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
                "platform": "channels",
                "account_id": account_id,
                "message": f"微信视频号登录成功！账号: {user_info.get('nickname', '未知')}",
                "user_info": user_info,
                "cookies_saved": len(cookies),
                "screenshot": str(success_ss),
            }

        except Exception as e:
            err_ss = SKILL_ROOT / ".temp" / f"wx_login_{account_id}_error.png"
            try:
                await page.screenshot(path=str(err_ss))
            except Exception:
                pass
            log.error(f"视频号登录异常: {e}")
            return {
                "success": False,
                "error_code": "LOGIN_ERROR",
                "message": f"视频号登录过程出错: {e}",
                "screenshot": str(err_ss) if Path(err_ss).exists() else None,
            }
        finally:
            await browser.close()


async def _check_login_success(page) -> bool:
    """验证视频号页面是否处于已登录状态"""
    # 负向检测
    login_indicators = [
        '[class*="login-container"]',
        '[class*="scan-login"]',
        '[class*="qr-login"]',
        'text="微信扫码登录"',
        'text="扫描二维码"',
        'text="请使用微信扫码登录"',
        '[class*="login-page"]',
    ]
    for sel in login_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"视频号：检测到未登录元素: {sel}")
                return False
        except Exception:
            continue

    # 正向检测
    positive_indicators = [
        '[class*="user-info"]',
        '[class*="profile-info"]',
        '[class*="header-avatar"]',
        'text="发布"',
        'text="发表"',
        '[class*="post-create"]',
        '[class*="creator-platform"]',
        '[class*="channel-name"]',
    ]
    for sel in positive_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"视频号：检测到已登录元素: {sel}")
                return True
        except Exception:
            continue

    # 检查 URL（登录成功后 URL 会变化）
    current_url = page.url
    if "platform" in current_url or "post" in current_url or current_url.startswith(CHANNELS_UPLOAD_URL):
        # URL 已是创作者平台路径
        try:
            cookies = await page.context.cookies()
            cookie_names = {c["name"] for c in cookies}
            found_auth = [n for n in CHANNELS_AUTH_COOKIES if n in cookie_names]
            if found_auth:
                log.debug(f"视频号 Cookie 验证通过: {found_auth}")
                return True
        except Exception:
            pass

    return False


async def _extract_user_info(page) -> dict:
    """尝试从页面提取视频号用户信息"""
    info = {}
    for sel in [
        '[class*="channel-name"]',
        '[class*="nickname"]',
        '[class*="username"]',
        '[class*="profile"] [class*="name"]',
    ]:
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
# 3. 带 Session 的浏览器上下文（供 channels_upload 复用）
# ============================================================

async def create_context_with_session(playwright_instance, account_id: str = "default", headless: bool = False):
    """
    创建带视频号登录态的浏览器上下文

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
                f"视频号账号 '{account_id}' 未登录。请先执行:\n"
                f"  python scripts/channels_auth.py login --account {account_id}\n"
                "或在对话中说'扫码登录视频号'\n\n"
                "⚠️ 登录时需要微信 App 扫码"
            ),
        }

    try:
        cookies = json.loads(cookies_file.read_text(encoding="utf-8"))
        if not cookies:
            cookies_file.unlink()
            return None, {
                "success": False,
                "error_code": "EMPTY_SESSION",
                "message": f"视频号账号 '{account_id}' 的登录数据为空，需要重新用微信扫码登录。",
            }
    except (json.JSONDecodeError, OSError) as e:
        return None, {
            "success": False,
            "error_code": "CORRUPTED_SESSION",
            "message": f"视频号登录数据损坏（{e}），需重新扫码登录。",
        }

    browser, context = await launch_browser(playwright_instance, headless=headless)
    await context.add_cookies(cookies)
    return browser, context


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="微信视频号创作者平台登录管理")
    sub = parser.add_subparsers(dest="action")

    p_login = sub.add_parser("login", help="微信扫码登录视频号")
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
            print("\n视频号已登录账号:")
            for a in accounts:
                print(f"  * {a}")
        else:
            print("暂无已登录的视频号账号。运行 python scripts/channels_auth.py login 开始使用。")
    elif args.action == "check":
        valid = check_session_valid(args.account)
        print(f"视频号账号 '{args.account}' 登录状态: {'有效' if valid else '无效或不存在'}")
    else:
        parser.print_help()


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
