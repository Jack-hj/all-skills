"""
登录 & Session 管理

功能：
- 扫码登录抖音创作者服务中心
- Session 持久化（cookies + auth_state）
- 多账号支持（独立 session 目录）
- 登录态有效性检查
- 过期自动清理
- 反检测浏览器环境
"""

import asyncio
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

# Skill 目录结构
SKILL_ROOT = Path(__file__).parent.parent
DATA_HOME = Path(os.environ.get("DOUYIN_AGENT_HOME", Path.home() / ".douyin-agent"))
SESSIONS_DIR = DATA_HOME / "sessions"

from .utils import log, get_stealth_js, CHROME_VERSION, cleanup_temp_files


# ============================================================
# 1. 多账号 Session 管理
# ============================================================

def get_session_dir(account_id: str) -> Path:
    """获取指定账号的 session 存储目录"""
    dir_path = SESSIONS_DIR / account_id
    dir_path.mkdir(parents=True, exist_ok=True)
    return dir_path


def list_accounts() -> list[str]:
    """列出所有已登录过的账号"""
    if not SESSIONS_DIR.exists():
        return []
    accounts = []
    for d in SESSIONS_DIR.iterdir():
        if d.is_dir() and (d / "cookies.json").exists():
            accounts.append(d.name)
    return accounts


def remove_account(account_id: str, confirm: bool = False) -> dict:
    """
    删除指定账号的 session 数据

    Args:
        account_id: 账号标识
        confirm: 是否已确认（安全保护）
    """
    session_dir = get_session_dir(account_id)
    if not session_dir.exists():
        return {"success": False, "message": f"账号 {account_id} 不存在"}

    if not confirm:
        return {
            "success": False,
            "message": f"⚠️ 删除账号 {account_id} 的登录数据是不可逆操作！请传入 --confirm 确认",
        }

    shutil.rmtree(session_dir)
    log.info(f"已删除账号 {account_id} 的登录数据")
    return {
        "success": True,
        "message": f"账号 {account_id} 的登录数据已清除，下次使用需重新扫码登录",
    }


def check_session_valid(account_id: str = "default") -> bool:
    """快速检查 session 文件是否存在且非空"""
    cookies_file = get_session_dir(account_id) / "cookies.json"
    if not cookies_file.exists():
        return False

    try:
        data = json.loads(cookies_file.read_text(encoding="utf-8"))
        # 检查是否有实际 cookie 数据
        return len(data) > 0 and isinstance(data, list)
    except (json.JSONDecodeError, OSError):
        return False


def cleanup_expired_sessions(max_days: int = 30) -> int:
    """清理超过 N 天未使用或已失效的 session

    清理条件（满足任一即清理）:
    1. 目录 mtime 超过 max_days 天未更新
    2. cookies.json 不存在、为空或内容无效
    """
    import time as _time
    if not SESSIONS_DIR.exists():
        return 0
    cleaned = 0
    now = _time.time()
    for acct_dir in SESSIONS_DIR.iterdir():
        if not acct_dir.is_dir():
            continue
        try:
            mtime = acct_dir.stat().st_mtime
            age_days = (now - mtime) / 86400

            # 条件 1: 目录过期
            dir_expired = age_days > max_days

            # 条件 2: cookies 文件检查
            cookies_file = acct_dir / "cookies.json"
            cookies_invalid = False
            if not cookies_file.exists():
                cookies_invalid = True
            else:
                try:
                    data = json.loads(cookies_file.read_text(encoding="utf-8"))
                    if not data or (isinstance(data, list) and len(data) == 0):
                        cookies_invalid = True
                    # 检查是否所有 cookie 都已过期
                    elif isinstance(data, list):
                        import time as _t
                        all_expired = True
                        for c in data:
                            exp = c.get("expires", -1)
                            if exp and exp > _t.time():
                                all_expired = False
                                break
                        if all_expired and len(data) > 0:
                            cookies_invalid = True
                except (json.JSONDecodeError, OSError):
                    cookies_invalid = True

            should_clean = dir_expired or cookies_invalid
            reason = []
            if dir_expired:
                reason.append(f"{age_days:.0f}天未用")
            if cookies_invalid:
                reason.append("cookies无效")

            if should_clean:
                shutil.rmtree(acct_dir)
                cleaned += 1
                log.info(f"清理 session: {acct_dir.name}（{' + '.join(reason)}）")
        except Exception as e:
            log.warning(f"清理 session 失败 {acct_dir.name}: {e}")
    return cleaned


# ============================================================
# 2. 扫码登录流程
# ============================================================

async def do_login(account_id: str = "default", timeout: int = 120):
    """
    执行扫码登录

    流程：
    1. 启动反检测浏览器
    2. 打开创作者服务中心
    3. 等待用户扫描二维码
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
            log.info("正在打开抖音创作者服务中心...")
            await page.goto("https://creator.douyin.com/creator-micro/home", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

            # 截图保存到 .temp/
            screenshot_path = SKILL_ROOT / ".temp" / f"login_{account_id}_before.png"
            await page.screenshot(path=str(screenshot_path), full_page=False)
            log.debug(f"登录前截图: {screenshot_path}")

            current_url = page.url
            log.info(f"当前页面: {current_url}")

            # ====== 初始登录状态检测（处理已登录的情况）======
            # 浏览器可能复用了之前的登录态，打开即已登录
            if await _check_login_success(page):
                log.info("检测到已登录状态！跳过扫码流程")
                # 直接进入成功流程
                pass
            elif "login" in current_url or "passport" in current_url:
                log.info("检测到登录页面，等待二维码...")
            else:
                # 尝试找登录按钮
                login_btn = None
                for selector in [
                    'text="登录"',
                    '[class*="login"]',
                    'a[href*="login"]',
                    'a[href*="passport"]',
                    'text="Sign in"',
                ]:
                    try:
                        el = await page.query_selector(selector)
                        if el and await el.is_visible():
                            login_btn = el
                            break
                    except Exception:
                        continue

                if login_btn:
                    log.info("点击登录按钮...")
                    await login_btn.click()
                    await asyncio.sleep(3)
                else:
                    log.info("未找到登录按钮，等待页面加载...")

            # 等待二维码出现或自动登录完成
            qr_detected = False
            start_time = asyncio.get_event_loop().time()

            while True:
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    # 超时截图
                    to_path = SKILL_ROOT / ".temp" / f"login_{account_id}_timeout.png"
                    await page.screenshot(path=str(to_path))
                    return {
                        "success": False,
                        "error_code": "LOGIN_TIMEOUT",
                        "message": (
                            f"登录超时（{timeout}s）。请确认：\n"
                            "1. 二维码已弹出\n"
                            "2. 使用抖音 App 扫码\n"
                            "3. 网络连接正常"
                        ),
                        "screenshot": str(to_path),
                    }

                # 检查是否已登录成功（URL 变化）
                current_url = page.url
                if "login" not in current_url and "passport" not in current_url:
                    if await _check_login_success(page):
                        log.info("登录成功！")
                        break

                # 检测二维码（限定在登录区域内，避免误匹配其他 canvas）
                try:
                    qr_element = await page.query_selector(
                        '[class*="login"] canvas, [class*="scan"] canvas, '
                        'img[src*="qr"], [class*="qrcode"], [id*="qr"]'
                    )
                    if qr_element and await qr_element.is_visible():
                        if not qr_detected:
                            qr_detected = True
                            log.info("二维码已出现，请在手机上扫码...")
                            # 截图给用户看
                            qr_ss = SKILL_ROOT / ".temp" / f"qr_{account_id}.png"
                            await page.screenshot(path=str(qr_ss))
                except Exception:
                    pass

                await asyncio.sleep(2)

            # === 登录成功后 ===
            await asyncio.sleep(3)

            success_ss = SKILL_ROOT / ".temp" / f"login_{account_id}_success.png"
            await page.screenshot(path=str(success_ss))

            cookies = await context.cookies()
            state = {
                "logged_in_at": datetime.now(timezone.utc).isoformat(),
                "url": page.url,
                "title": await page.title(),
                "cookie_count": len(cookies),
            }

            # 持久化
            with open(session_dir / "cookies.json", "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            with open(session_dir / "state.json", "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)

            user_info = await _extract_user_info(page)

            return {
                "success": True,
                "account_id": account_id,
                "message": f"登录成功！账号: {user_info.get('nickname', '未知')}",
                "user_info": user_info,
                "cookies_saved": len(cookies),
                "screenshot": str(success_ss),
            }

        except Exception as e:
            err_ss = SKILL_ROOT / ".temp" / f"login_{account_id}_error.png"
            try:
                await page.screenshot(path=str(err_ss))
            except Exception:
                pass
            log.error(f"登录异常: {e}")
            return {
                "success": False,
                "error_code": "LOGIN_ERROR",
                "message": f"登录过程出错: {e}",
                "screenshot": str(err_ss) if err_ss.exists() else None,
            }
        finally:
            await browser.close()


async def _check_login_success(page) -> bool:
    """验证当前页面是否表示已登录状态

    抖音创作者中心是 SPA，登录以模态框形式弹出（URL 不变）。
    因此必须先做"负向检测"：如果页面上存在登录相关的 UI 元素，
    说明用户尚未登录，无论 URL 如何都应返回 False。

    检测优先级：
      1. 负向指标（登录UI可见 → 一定未登录）
      2. 正向指标（已登录标志可见 → 已登录）
      3. Session Cookie 验证（最终兜底）
    """
    # ====== 第一关：负向检测（未登录标志）======
    # 如果这些元素可见，说明登录弹窗还在 → 一定没登录
    #
    # ⚠️ 重要：不能用裸 'canvas' 选择器！
    #    已登录的创作者首页"数据中心"区域有 <canvas> 图表（播放量趋势图），
    #    裸 canvas 会误匹配到它，导致已登录页面被判定为"未登录"。
    #    QR 码 canvas 通过其他选择器（qrcode/scan/文字等）足以覆盖。
    login_indicators = [
        # 二维码 / 扫码登录（使用精确选择器）
        'img[src*="qr"]',                      # QR image
        '[class*="qrcode"]',                   # QR code container
        '[id*="qrcode"]',
        '[class*="qr-code"]',
        '[class*="scan"]',                     # "扫码登录" 文字区域
        'div[class*="login"] canvas',          # 仅限登录容器内的 canvas
        'section[class*="login"] canvas',
        '[class*="login-modal"] canvas',
        '[class*="login-box"] canvas',
        '[class*="login-panel"] canvas',
        # 登录表单 / 模态框
        '[class*="login-modal"]',              # 登录模态框
        '[class*="login-box"]',
        '[class*="login-form"]',
        '[class*="login-panel"]',
        '[class*="login-popup"]',
        'input[placeholder*="手机"]',          # 手机号输入框
        'input[placeholder*="验证码"]',         # 验证码输入框
        # 抖音特有的登录相关文字
        'text="扫码登录"',
        'text="验证码登录"',
        'text="密码登录"',
        'text="登录/注册"',
        'text="我是创作者"',                    # 登录 tab 标签
        'text="我是MCN机构"',
        'text="如何扫码"',
    ]

    for sel in login_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"检测到未登录元素: {sel} → 判定为未登录")
                return False
        except Exception:
            continue

    # ====== 第二关：正向检测（已登录标志）======
    positive_indicators = [
        '[class*="avatar"][src]',             # 有 src 的头像（说明已加载用户头像）
        'text="退出"',
        'text="发布视频"',
        'text="发布作品"',
        '[class*="publish-btn"]',
        '[class*="nickname"]:not(:empty)',     # 非空的昵称
        '[class*="user-info"]',
        '[class*="creator-nav"]',              # 创作者导航栏（登录后出现）
        '[data-testid*="avatar"]',
    ]

    for sel in positive_indicators:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                log.debug(f"检测到已登录元素: {sel}")
                return True
        except Exception:
            continue

    # ====== 第三关：Session Cookie 兜底验证 ======
    # 通过 context.cookies() 检查是否有真实认证 cookie
    try:
        cookies = await page.context.cookies()
        cookie_names = {c["name"] for c in cookies}
        # 抖音真实 session cookie 名称
        auth_cookie_names = [
            "sessionid", "sessionid_ss",
            "sid_tt", "sidguard",
            "passport_auth_status",
            "login_userid",
            "uid_tt",
        ]
        found_auth = [n for n in auth_cookie_names if n in cookie_names]
        if found_auth:
            log.debug(f"Cookie 验证通过，发现认证 Cookie: {found_auth}")
            return True
        else:
            log.debug(f"Cookie 验证失败: 未找到认证 Cookie (现有: {cookie_names})")
            return False
    except Exception as e:
        log.warning(f"Cookie 验证异常: {e}，保守返回 False")
        return False


async def _extract_user_info(page) -> dict:
    """尝试从页面提取用户信息"""
    info = {}
    try:
        # 尝试多种选择器提取昵称
        for sel in ['[class*="nickname"]', '[class*="username"]', '[class*="user-name"]', '.avatar + *']:
            try:
                el = await page.query_selector(sel)
                if el:
                    text = (await el.inner_text()).strip()
                    if text and len(text) < 50:
                        info["nickname"] = text
                        break
            except Exception:
                continue
    except Exception:
        pass
    info["login_url"] = page.url
    info["login_time"] = datetime.now(timezone.utc).isoformat()
    return info


# ============================================================
# 3. 带 Session 的浏览器上下文（供 upload/analytics 复用）
# ============================================================

async def create_context_with_session(playwright_instance, account_id: str = "default", headless: bool = False):
    """
    创建带已有登录态的浏览器上下文

    供 upload.py 和 analytics.py 复用，避免重复写登录逻辑。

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
                f"账号 '{account_id}' 未登录。请先执行:\n"
                f"  python scripts/auth.py login --account {account_id}\n"
                "或在对话中说'扫码登录抖音'"
            ),
        }

    try:
        cookies = json.loads(cookies_file.read_text(encoding="utf-8"))
        if not cookies:
            cookies_file.unlink()
            return None, {
                "success": False,
                "error_code": "EMPTY_SESSION",
                "message": f"账号 '{account_id}' 的登录数据为空，需要重新扫码登录。",
            }
    except (json.JSONDecodeError, OSError) as e:
        return None, {
            "success": False,
            "error_code": "CORRUPTED_SESSION",
            "message": f"登录数据损坏（{e}），需重新扫码登录。",
        }

    browser, context = await launch_browser(
        playwright_instance,
        headless=headless,
    )
    await context.add_cookies(cookies)
    return browser, context


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="douyin-agent 登录管理")
    sub = parser.add_subparsers(dest="action")

    # 登录子命令
    p_login = sub.add_parser("login", help="扫码登录")
    p_login.add_argument("--account", default="default", help="账号标识")

    # 查看账号列表
    sub.add_parser("list", help="列出已登录账号")

    # 删除账号
    p_remove = sub.add_parser("remove", help="删除账号登录数据")
    p_remove.add_argument("--account", required=True)
    p_remove.add_argument("--confirm", action="store_true")

    # 清理过期 session
    p_cleanup = sub.add_parser("cleanup", help="清理过期登录数据")
    p_cleanup.add_argument("--days", type=int, default=30)

    # 检查登录态
    p_check = sub.add_parser("check", help="检查登录态是否有效")
    p_check.add_argument("--account", default="default")

    args = parser.parse_args()

    if args.action == "login":
        result = await do_login(args.account)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    elif args.action == "list":
        accounts = list_accounts()
        if accounts:
            print("\n已登录的账号:")
            for a in accounts:
                sd = get_session_dir(a)
                sf = sd / "state.json"
                info = ""
                if sf.exists():
                    try:
                        st = json.loads(sf.read_text(encoding="utf-8"))
                        info = f" - {st.get('title', '')} ({st.get('logged_in_at', '')[:10]})"
                    except Exception:
                        pass
                print(f"  * {a}{info}")
        else:
            print("暂无已登录的账号。运行 `python scripts/auth.py login` 开始使用。")

    elif args.action == "remove":
        result = remove_account(args.account, args.confirm)
        print(result["message"])

    elif args.action == "cleanup":
        cleaned = cleanup_expired_sessions(args.days)
        print(f"已清理 {cleaned} 个过期 session")
        c = cleanup_temp_files()
        print(f"临时文件清理: {c} 个")

    elif args.action == "check":
        valid = check_session_valid(args.account)
        status = "有效" if valid else "无效或不存在"
        print(f"账号 '{args.account}' 的登录状态: {status}")
        if not valid:
            print("提示: 运行 python scripts/auth.py login --account default 重新登录")

    else:
        parser.print_help()


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
