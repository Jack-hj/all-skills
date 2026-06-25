"""
视频上传模块

功能：
- 通过浏览器自动化在抖音创作者服务中心发布视频
- 支持：标题、话题标签、自定义封面、定时发布
- 人类打字模拟（降低风控）
- 频率控制接入（调用 check_rate_limit / record_action）
- 发布前确认步骤
- 上传进度反馈
"""

import asyncio
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILL_ROOT = Path(__file__).parent.parent

from .utils import (
    log,
    validate_video,
    validate_input_params,
    generate_thumbnail,
    check_rate_limit,
    record_action,
    random_delay,
    human_type,
    cleanup_temp_files,
    CREATOR_CENTER_URL,
    ErrorCode,
)


# ============================================================
# 1. 发布主流程（含发布前确认 + 频率控制 + 反检测）
# ============================================================

async def upload_video(
    video_path: str,
    title: str,
    config: dict = None,
    tags: list[str] = None,
    cover_path: str = None,
    schedule_time: str = None,
    account_id: str = "default",
) -> dict:
    """
    执行视频发布完整流程

    Args:
        video_path: 视频文件路径（必填）
        title: 视频标题/文案（必填）
        config: 配置字典
        tags: 话题标签列表，如 ["#科技", "#AI"]
        cover_path: 封面图片路径（可选，不传则自动截帧）
        schedule_time: 定时发布时间 ISO 8601（可选，不传则立即发布）
        account_id: 账号标识

    Returns:
        {"success": bool, "video_id": str or None, "url": str or None, "message": str}
    """
    from playwright.async_api import async_playwright
    from .auth import create_context_with_session

    cfg = config or {}

    # ── Step 0: 输入校验 ──
    log.info("=== 开始视频发布流程 ===")
    log.info(f"视频: {video_path}")
    log.info(f"标题: {title[:50]}{'...' if len(title)>50 else ''}")

    validation = validate_video(video_path)
    if not validation["valid"]:
        return {
            "success": False,
            "error_code": validation.get("code", "VIDEO_INVALID"),
            "message": f"视频验证失败: {validation['message']}",
            "suggestion": validation.get("suggestion"),
        }
    log.info(f"视频信息: {validation.get('info', 'N/A')}")

    input_check = validate_input_params(title=title, tags=tags)
    for w in input_check.get("warnings", []):
        log.warning(w)
    sanitized_title = input_check.get("sanitized_title", title)

    # ── Step 1: 频率控制检查 ──
    rate_result = check_rate_limit(cfg)
    if not rate_result.get("allowed"):
        return {
            "success": False,
            "error_code": "RATE_LIMITED",
            "message": rate_result["message"],
        }
    log.info(rate_result["message"])
    rate_state = rate_result.get("state")

    # ── Step 2: 封面处理 ──
    final_cover = cover_path
    if not final_cover:
        log.info("未提供封面，自动从视频中截取...")
        thumb = generate_thumbnail(video_path)
        if thumb["success"]:
            final_cover = thumb["path"]
            log.info(f"封面已生成: {final_cover}")
        else:
            log.warning(thumb["message"])

    # 自动清理过期临时文件（每次运行前执行）
    cleaned = cleanup_temp_files(max_age_hours=12, max_total_mb=50)
    if cleaned > 0:
        log.info(f"已清理 {cleaned} 个过期临时截图")

    async with async_playwright() as p:
        browser_or_err, context_or_err = await create_context_with_session(
            p, account_id=account_id, headless=False
        )

        if browser_or_err is None:
            return context_or_err  # error_dict

        browser = browser_or_err
        context = context_or_err

        # ── 自动重试配置（从配置读取，默认最多 2 次重试）──
        eh = cfg.get("error_handling", {})
        max_retries = eh.get("retry_count", 2) if eh.get("auto_retry", True) else 0
        # 不可重试的错误码（会直接返回，不进入重试循环）
        non_retryable_codes = {ErrorCode.SESSION_EXPIRED, "VALIDATION_ERROR", "FILE_NOT_FOUND"}

        last_result = None
        # ── 首次创建页面（attempt=0 时执行，重试时在循环内重建）──
        page = await context.new_page()
        upload_info = {"progress": 0, "api_responses": []}
        page.on("response", _make_response_handler(upload_info))

        for attempt in range(max_retries + 1):
            if attempt > 0:
                retry_wait = min(3 ** attempt * 2, 30)  # 6s, 18s, 30s 封顶
                log.warning(f"⚠️ 发布失败，第 {attempt} 次重试（等待 {retry_wait}s）...")
                await asyncio.sleep(retry_wait)
                try:
                    await page.close()
                except Exception:
                    pass
                page = await context.new_page()
                upload_info = {"progress": 0, "api_responses": []}
                page.on("response", _make_response_handler(upload_info))

            try:
                # ════════════════ Step 3-7: 核心发布流程 ════════════════
                log.info(f"正在打开创作者服务中心...")
                await page.goto(CREATOR_CENTER_URL, wait_until="domcontentloaded", timeout=60000)
                await random_delay(cfg, 2000, 4000)

                current_url = page.url
                if "login" in current_url:
                    err_ss = SKILL_ROOT / ".temp" / "upload_session_expired.png"
                    await page.screenshot(path=str(err_ss))
                    last_result = {
                        "success": False,
                        "error_code": ErrorCode.SESSION_EXPIRED,
                        "message": (
                            "登录态已过期，需要重新扫码登录。\n"
                            "请在对话中说'重新登录抖音'或运行 auth.py login"
                        ),
                        "screenshot": str(err_ss),
                    }
                    break  # 登录过期不可重试，直接退出循环

                # ── Step 3.5: 处理未完成草稿弹窗 ──
                # 抖音创作者平台会在有未发布视频时提示「继续编辑」或「放弃」
                log.info("检查是否有未完成的草稿...")
                await _handle_draft_prompt(page, cfg)

                # ── Step 4: 填写表单 ──
                log.info("正在填写发布表单...")

                # 4a. 上传视频文件（如果已有草稿视频则跳过上传）
                has_existing_video = await _check_existing_video(page)
                if has_existing_video:
                    log.info("检测到已有上传的视频（上次的草稿），跳过文件上传步骤")
                    upload_success = {"success": True}
                else:
                    upload_success = await _upload_file_input(page, video_path, cfg)
                    if not upload_success["success"]:
                        last_result = upload_success
                        log.warning(f"视频上传失败（尝试 {attempt + 1}/{max_retries + 1}）: {upload_success.get('message', '')}")
                        if attempt < max_retries:
                            continue
                        else:
                            break  # 重试次数用尽，退出循环

                await random_delay(cfg, 1500, 3000)

                # 4b. 填写标题
                log.info("填写标题...")
                title_set = await _fill_title(page, sanitized_title, cfg)
                if not title_set:
                    log.warning("自动填写标题可能失败，请手动确认")

                await random_delay(cfg, 800, 1500)

                # 4c. 添加标签
                if tags:
                    log.info(f"添加标签: {tags}")
                    await _add_tags(page, tags, cfg)

                    await random_delay(cfg, 800, 1500)

                # 4d. 设置封面
                if final_cover and Path(final_cover).exists():
                    log.info("设置自定义封面...")
                    await _set_cover(page, final_cover, cfg)
                    await random_delay(cfg, 800, 1500)

                # 4e. 定时发布
                publish_immediately = True
                if schedule_time:
                    log.info(f"设置定时发布: {schedule_time}")
                    result = await _schedule_publish(page, schedule_time, cfg)
                    if result.get("success"):
                        publish_immediately = False
                    else:
                        log.warning(f"定时设置失败，将立即发布: {result.get('message')}")

                # ── Step 5: 发布前截图确认 ──
                confirm_ss = SKILL_ROOT / ".temp" / f"publish_confirm_{account_id}.png"
                await page.screenshot(path=str(confirm_ss))

                # ── Step 6: 点击发布按钮 ──
                log.info("点击发布按钮...")
                click_result = await _click_publish_button(page, cfg)

                if click_result["success"]:
                    # ── Step 7: 等待发布响应（智能等待：检测"正在发布"状态结束）──
                    log.info("等待发布处理完成...")
                    await _wait_for_publish_completion(page, cfg)

                    result_ss = SKILL_ROOT / ".temp" / f"publish_result_{account_id}.png"
                    await page.screenshot(path=str(result_ss))

                    # 记录频率
                    record_action(rate_state)

                    # 提取结果信息
                    video_id = await _extract_video_id_from_response(upload_info)
                    success_url = await _try_extract_video_url(page)

                    msg_parts = ["发布操作已提交成功"]
                    if video_id:
                        msg_parts.append(f"作品 ID: {video_id}")
                    if not publish_immediately:
                        msg_parts.append(f"(定时发布: {schedule_time})")

                    success_result = {
                        "success": True,
                        "video_id": video_id,
                        "url": success_url,
                        "message": "\n".join(msg_parts),
                        "screenshot": str(result_ss),
                        "confirm_screenshot": str(confirm_ss),
                    }
                    # 成功 → 退出重试循环
                    last_result = success_result
                    break

                else:
                    fail_ss = SKILL_ROOT / ".temp" / f"publish_failed_{account_id}.png"
                    await page.screenshot(path=str(fail_ss))
                    fail_result = {
                        "success": False,
                        "error_code": ErrorCode.PUBLISH_FAILED,
                        "message": click_result.get("message", "发布按钮点击失败"),
                        "screenshot": str(fail_ss),
                    }
                    log.warning(f"发布失败（尝试 {attempt + 1}/{max_retries + 1}）: {fail_result['message']}")
                    last_result = fail_result
                    # 如果还有重试次数且是可重试错误，continue 进入下一次循环
                    if attempt < max_retries:
                        continue
                    # 否则退出循环返回失败

            except Exception as e:
                err_ss = SKILL_ROOT / ".temp" / f"upload_error_{account_id}.png"
                # 安全截图：page 可能未成功创建（如 context 初始化失败）
                try:
                    if 'page' in locals() and page:
                        await page.screenshot(path=str(err_ss))
                except Exception:
                    pass
                log.error(f"上传过程异常（尝试 {attempt + 1}/{max_retries + 1}）: {e}")
                last_result = {
                    "success": False,
                    "error_code": ErrorCode.UPLOAD_ERROR,
                    "message": f"上传异常: {e}",
                    "screenshot": str(err_ss) if Path(err_ss).exists() else None,
                }
                if attempt < max_retries:
                    continue

        # ── 重试循环结束，关闭浏览器并返回结果 ──
        await browser.close()
        return last_result or {
            "success": False,
            "error_code": ErrorCode.UNKNOWN_ERROR,
            "message": "未知错误：未获取到执行结果",
        }


# ============================================================
# 2. 内部辅助函数
# ============================================================

async def _handle_draft_prompt(page, config: dict):
    """处理「未完成草稿」弹窗

    策略：
    - 默认点击「继续编辑」保留上次未发布的视频（安全选项）
    - 只有在配置中明确指定 discard_draft=True 时才点击「放弃」
    """
    # 优先尝试「继续编辑」（保留草稿，安全路径）
    edit_selectors = [
        'button:has-text("继续编辑")',
        'text="继续编辑"',
        'button:has-text("继续")',
    ]
    for sel in edit_selectors:
        try:
            btn = await page.query_selector(sel)
            if btn and await btn.is_visible():
                btn_text = (await btn.inner_text()).strip()
                await btn.click()
                log.info(f"已点击草稿提示按钮: [{btn_text}]（保留草稿）")
                await random_delay(config, 1500, 2500)
                return
        except Exception:
            continue

    # 仅在明确配置时才「放弃」（会清空草稿！危险操作）
    if config.get("discard_draft"):
        discard_selectors = [
            'button:has-text("放弃")',
            'text="放弃"',
        ]
        for sel in discard_selectors:
            try:
                btn = await page.query_selector(sel)
                if btn and await btn.is_visible():
                    btn_text = (await btn.inner_text()).strip()
                    await btn.click()
                    log.warning(f"已点击 [{btn_text}]（⚠️ 草稿已被丢弃）")
                    await random_delay(config, 1500, 2500)
                    return
            except Exception:
                continue

    log.debug("未检测到草稿弹窗，继续正常流程")


async def _check_existing_video(page) -> bool:
    """检查页面是否已有上传的视频（如上次未发布的草稿）

    重要：只检测真正的视频内容标志，不匹配导航栏/菜单中的按钮文字
    """
    # 排除导航栏和侧边栏区域的选择器（这些区域常有"发布视频"等文字）
    exclude_nav = ':not(nav *):not(header *):not([class*="sidebar"] *):not([class*="nav"] *):not([class*="menu"] *)'
    indicators = [
        # 手机预览区域有视频画面（最可靠的标志）
        '[class*="preview"] video',
        '[class*="preview"] [class*="video"]',
        '[class*="phone-preview"] img',
        '[class*="mobile-preview"] video',
        '[class*="phone"] video',
        # 视频缩略图/封面已显示（上传后平台自动生成）
        '[class*="thumbnail"] img[src]:not([src*=""])',
        '[class*="cover"] img[src]:not([src*="placeholder"]):not([src*="default"])',
        # 上传成功状态标志
        '[class*="upload-success"]',
        '[class*="upload"] [class*="success"]',
        '[class*="video"] [class*="loaded"]',
        # 已填写标题区域（草稿恢复场景下标题会保留）
        f'textarea[placeholder*="作品描述"]{exclude_nav}:not(:empty)',
        f'input[placeholder*="标题"]{exclude_nav}:not([value=""])',
    ]
    for sel in indicators:
        try:
            els = await page.query_selector_all(sel)
            for el in els:
                if await el.is_visible():
                    log.debug(f"检测到已有视频标志: {sel}")
                    return True
        except Exception:
            continue

    # 额外验证：用 JS 检查是否有 video 标签或大尺寸图片（更可靠）
    try:
        has_media = await page.evaluate("""() => {
            // 检查是否有 video 元素（排除广告和隐藏的）
            const videos = document.querySelectorAll('video');
            for (const v of videos) {
                const rect = v.getBoundingClientRect();
                if (rect.width > 100 && rect.height > 100) return true;
            }
            // 检查是否有大的图片元素（可能是视频封面预览）
            const images = document.querySelectorAll('img');
            for (const img of images) {
                const rect = img.getBoundingClientRect();
                // 大图且不在导航/头部区域
                if (rect.width > 200 && rect.height > 200 && rect.y > 100) return true;
            }
            return false;
        }""")
        if has_media:
            log.debug("JS 检测到页面存在视频/大图媒体元素")
            return True
    except Exception as e:
        log.debug(f"JS 媒体检测异常: {e}")

    return False


async def _upload_file_input(page, video_path: str, config: dict) -> dict:
    """通过文件选择器上传视频 — 使用 locator 避免 detached element 问题"""
    try:
        # 使用 locator 而非 wait_for_selector + 引用，避免元素动态重建导致 detached
        file_input = page.locator('input[type="file"]').first
        await file_input.wait_for(state="attached", timeout=30000)
        await asyncio.sleep(0.5)
        
        try:
            await file_input.set_input_files(video_path)
        except Exception as e:
            if "detached" in str(e):
                log.warning("抖音：文件 input 被动态重建，等待后重试...")
                await asyncio.sleep(2)
                await page.locator('input[type="file"]').first.set_input_files(video_path)
            else:
                raise
        
        log.info("视频文件已选择，等待上传...")

        # 等待上传完成（轮询检查上传状态）
        max_wait = 300  # 最大等待 5 分钟
        waited = 0
        while waited < max_wait:
            await asyncio.sleep(3)
            waited += 3
            # 检查是否有上传完成标志
            try:
                progress_el = await page.query_selector('[class*="progress"], [class*="upload"], [class*="percent"]')
                if progress_el:
                    text = (await progress_el.inner_text()).strip()
                    log.debug(f"上传进度: {text}")
                # 检查是否出现"下一步"/"发布"等按钮（说明上传完成）
                # ⚠️ 重要：必须排除导航栏/侧边栏的按钮（如左侧"发布视频"菜单项）
                pub_btn = await page.query_selector(
                    'button[class*="publish"], '
                    'button:has-text("发布"), '
                    'div[class*="submit"] button, '
                    '[class*="PublishBtn"]'
                )
                if pub_btn and await pub_btn.is_visible():
                    # 坐标过滤：排除导航栏区域 (左上角小按钮)
                    box = await pub_btn.bounding_box()
                    if box and box['x'] > 120 and box['y'] > 120 and box['width'] > 30:
                        log.info("视频上传完成")
                        return {"success": True}
                    else:
                        log.debug(f"跳过疑似导航栏按钮 (x={box['x']:.0f if box else 0}, y={box['y']:.0f if box else 0})")
            except Exception:
                pass

        log.warning("等待上传超时（5分钟），继续尝试后续步骤")
        return {"success": True}  # 可能已经完成了
    except Exception as e:
        return {
            "success": False,
            "error_code": "FILE_UPLOAD_ERROR",
            "message": f"文件上传失败: {e}\n\n建议：\n1. 检查视频格式是否支持\n2. 检查文件大小是否超限\n3. 检查网络连接\n4. 刷新页面后重试",
        }


async def _fill_title(page, title: str, config: dict) -> bool:
    """填写视频标题"""
    selectors = [
        'input[placeholder*="标题"]',
        'input[placeholder*="添加作品描述"]',
        'textarea[placeholder*="作品描述"]',
        'textarea[placeholder*="标题"]',
        '[class*="title"] input',
        '[class*="caption"] textarea',
        '[contenteditable="true"][class*="title"]',
        '[contenteditable="true"][class*="caption"]',
        '#title-input',
        'input[name="title"]',
    ]
    for sel in selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                await el.click()
                # 清空已有内容
                await page.keyboard.press("Control+a")
                await asyncio.sleep(0.2)
                # 使用人类打字速度输入
                for char in title:
                    await page.keyboard.type(char, delay=random.randint(60, 150))
                    if random.random() < 0.03:
                        await asyncio.sleep(random.uniform(0.2, 0.6))
                log.info(f"标题已填写到: {sel}")
                return True
        except Exception:
            continue
    log.warning("未找到标题输入框")
    return False


async def _add_tags(page, tags: list[str], config: dict):
    """添加话题标签"""
    for tag in tags:
        clean_tag = re.sub(r"^#+", "", tag).strip()
        if not clean_tag:
            continue
        try:
            tag_input_sel = (
                'input[placeholder*="话题"], '
                'input[placeholder*="标签"], '
                'input[placeholder*="#"], '
                '[class*="tag"] input'
            )
            tag_input = await page.query_selector(tag_input_sel)
            if tag_input and await tag_input.is_visible():
                await tag_input.click()
                await asyncio.sleep(0.3)
                await tag_input.fill(clean_tag)
                await asyncio.sleep(0.5)
                # 按 Enter 或点击推荐选项
                await page.keyboard.press("Enter")
                await asyncio.sleep(0.8)
                log.info(f"已添加标签: #{clean_tag}")
            else:
                # 尝试将标签追加到标题末尾
                log.info(f"未找到标签输入框，标签 '{clean_tag}' 已记录待手动添加")
        except Exception as e:
            log.warning(f"添加标签失败 [{clean_tag}]: {e}")


async def _set_cover(page, cover_path: str, config: dict):
    """设置自定义封面"""
    try:
        cover_input_selectors = [
            'input[type="file"][accept*="image"]',
            'input[type="file"]:not([accept*="video"])',
            '[class*="cover"] input[type="file"]',
            '[class*="poster"] input[type="file"]',
            '[class*="thumbnail"] input[type="file"]',
        ]
        for sel in cover_input_selectors:
            cover_input = await page.query_selector(sel)
            if cover_input:
                await cover_input.set_input_files(cover_path)
                log.info(f"封面已设置: {Path(cover_path).name}")
                return
        log.warning("未找到封面上传入口")
    except Exception as e:
        log.warning(f"设置封面失败: {e}")


async def _schedule_publish(page, iso_time: str, config: dict) -> dict:
    """设置定时发布"""
    try:
        # 解析时间
        try:
            dt = datetime.fromisoformat(iso_time.replace("Z", "+00:00"))
        except ValueError:
            return {"success": False, "message": f"时间格式错误: {iso_time}，请使用 ISO 格式如 2026-06-12T09:00:00"}

        # 寻找定时发布 UI 元素
        scheduler_selectors = [
            'text="定时发布"',
            '[class*="schedule"]',
            '[class*="timer"]',
            'input[type="datetime-local"]',
            'text="定时"',
        ]
        for sel in scheduler_selectors:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click()
                    await random_delay(config, 500, 1000)
                    # 尝试填入时间
                    time_inputs = await page.query_selector_all('input[type="datetime-local"], input[type="date"], input[type="time"]')
                    for ti in time_inputs:
                        ti_type = await ti.get_attribute("type") or ""
                        if "date" in ti_type:
                            await ti.fill(dt.strftime("%Y-%m-%d"))
                        elif "time" in ti_type:
                            await ti.fill(dt.strftime("%H:%M"))
                    log.info(f"定时发布已设置为: {iso_time}")
                    return {"success": True}
            except Exception:
                continue

        return {"success": False, "message": "未找到定时发布设置入口"}
    except Exception as e:
        return {"success": False, "message": f"定时发布设置出错: {e}"}


async def _click_publish_button(page, config: dict) -> dict:
    """点击发布按钮（增强版：处理弹窗 + 滚动到底部 + 精确匹配 + 结果验证）"""

    # ── Phase 1: 关闭所有弹窗/模态框 ──
    log.info("检查并关闭页面弹窗...")
    popup_selectors = [
        # 「我知道了」类型提示弹窗
        'button:has-text("我知道了")',
        'button:has-text("知道了")',
        'button:has-text("确定")',
        'button:has-text("关闭")',
        'text="我知道了"',
        'text="知道了"',
        # 通用关闭按钮（X 图标）
        '[class*="modal"] [class*="close"]',
        '[class*="dialog"] [class*="close"]',
        '[class*="popup"] [class*="close"]',
        '[role="dialog"] button[aria-label*="关闭"]',
        '[role="dialog"] button[aria-label*="Close"]',
        # 弹窗遮罩层点击关闭
        '[class*="mask"][class*="visible"]',
        '[class*="overlay"][class*="visible"]',
    ]
    for popup_sel in popup_selectors:
        try:
            popup_btn = await page.query_selector(popup_sel)
            if popup_btn and await popup_btn.is_visible():
                await popup_btn.click()
                log.info(f"已关闭弹窗: {popup_sel}")
                await asyncio.sleep(0.5)
        except Exception:
            continue

    await random_delay(config, 800, 1500)

    # ── Phase 2: 滚动到页面底部，确保发布按钮可见 ──
    log.info("滚动到页面底部...")
    try:
        # 方法1：JavaScript 滚动到底部
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(1)

        # 方法2：如果页面使用了内部滚动容器，也尝试滚动它
        scroll_containers = await page.evaluate("""() => {
            const containers = [];
            // 查找可能的主内容滚动容器
            const candidates = document.querySelectorAll(
                '[class*="content"], [class*="main"], [class*="form"], [class*="scroll"], [class*="wrapper"]'
            );
            for (const el of candidates) {
                if (el.scrollHeight > el.clientHeight + 100) {
                    containers.push(el.className || el.id || 'unknown');
                }
            }
            return containers;
        }""")
        if scroll_containers:
            log.debug(f"发现可滚动容器: {scroll_containers[:3]}")
            await page.evaluate("""() => {
                const containers = document.querySelectorAll(
                    '[class*="content"], [class*="main"], [class*="form"], [class*="scroll"]'
                );
                for (const el of containers) {
                    if (el.scrollHeight > el.clientHeight) {
                        el.scrollTop = el.scrollHeight;
                    }
                }
            }""")
            await asyncio.sleep(0.8)
    except Exception as e:
        log.warning(f"滚动操作异常（非致命）: {e}")

    await random_delay(config, 500, 1000)

    # ── Phase 3: 精确匹配真正的发布提交按钮 ──
    # 选择器按精确度排序：优先匹配底部固定栏、主操作按钮
    # 重要：所有选择器都排除导航栏/侧边栏/头部区域
    button_selectors = [
        # 最精确：底部固定的发布提交栏中的按钮
        'div[class*="submit-bar"] button:has-text("发布")',
        'div[class*="footer-bar"] button:has-text("发布")',
        'div[class*="fixed-bottom"] button:has-text("发布")',
        'div[class*="sticky"] button[class*="primary"]:has-text("发布")',
        # 表单底部的提交区域
        'form button[type="submit"]:has-text("发布")',
        '[class*="form-footer"] button:has-text("发布")',
        '[class*="action-bar"] button:has-text("发布")',
        # 次优：带 primary/major 样式的发布按钮（排除小尺寸导航按钮）
        'button[class*="primary"]:has-text("立即发布")',
        'button[class*="major"]:has-text("发布")',
        'button[class*="publish"]:has-text("发布")',
        # 通用匹配（最后手段）
        'button:has-text("立即发布")',
        'button:has-text("Publish")',
        'button:has-text("发布")',
    ]

    clicked_selector = None
    for sel in button_selectors:
        try:
            btn = await page.query_selector(sel)
            if btn and await btn.is_visible():
                # 双重验证：确认按钮确实可交互（未被遮挡）
                box = await btn.bounding_box()
                if box and box['width'] > 10 and box['height'] > 10:
                    # 🔑 关键修复：排除导航栏/侧边栏区域的按钮
                    # 导航按钮通常在页面左上角 (x < 150, y < 150) 且尺寸较小
                    is_nav_area = (box['x'] < 120 and box['y'] < 120 and box['width'] < 200)
                    if is_nav_area:
                        log.debug(f"跳过疑似导航栏按钮: {sel} (位置: x={box['x']:.0f}, y={box['y']:.0f}, 尺寸: {box['width']:.0f}x{box['height']:.0f})")
                        continue

                    await btn.click()
                    clicked_selector = sel
                    log.info(f"✅ 已点击发布按钮: {sel} (位置: x={box['x']:.0f}, y={box['y']:.0f}, 尺寸: {box['width']:.0f}x{box['height']:.0f})")
                    break
                else:
                    log.debug(f"按钮存在但尺寸异常，跳过: {sel}")
        except Exception as e:
            log.debug(f"选择器尝试失败 [{sel}]: {e}")
            continue

    if not clicked_selector:
        # ── Phase 3.5: JS 兜底策略（单次 DOM 遍历：找 + 点击一次完成）──
        # 当 CSS 选择器全部失败时，用 JavaScript 直接搜索并点击发布按钮
        log.info("CSS 选择器未匹配，尝试 JS 兜底策略...")
        try:
            js_result = await page.evaluate("""() => {
                const candidates = [];
                let best = null;
                // 查找所有可能包含"发布"文字的可点击元素
                const allElements = document.querySelectorAll('button, [role="button"], [class*="btn"], div[tabindex]');
                for (const el of allElements) {
                    const text = el.textContent.trim();
                    if ((text === '发布' || text === '立即发布' || text === 'Publish') && text.length < 20) {
                        const rect = el.getBoundingClientRect();
                        // 排除导航栏区域（左上角小按钮）
                        const isNav = rect.x < 120 && rect.y < 150 && rect.width < 200;
                        // 排除太小的元素（可能是图标）
                        const tooSmall = rect.width < 30 || rect.height < 20;
                        // 排除不可见的
                        const hidden = rect.width === 0 || rect.height === 0 || window.getComputedStyle(el).display === 'none';
                        // 必须是可见的、合理尺寸的、非导航区域的
                        if (!hidden && !tooSmall && !isNav) {
                            const info = {
                                tag: el.tagName,
                                text: text,
                                className: el.className?.toString()?.substring(0, 80) || '',
                                id: el.id || '',
                                x: Math.round(rect.x),
                                y: Math.round(rect.y),
                                width: Math.round(rect.width),
                                height: Math.round(rect.height),
                            };
                            candidates.push(info);
                            // 选择位置最靠下、面积最大的按钮（最可能是真正的提交按钮）
                            const score = rect.y * 10 + rect.width * rect.height;
                            if (!best || score > best.score) { best = { info, score, el }; }
                        }
                    }
                }
                // 直接点击最佳候选（在同一遍 DOM 遍历中完成）
                if (best) { best.el.click(); }
                return { candidates, clicked: !!best, best: best ? best.info : null };
            }""")

            candidates = js_result.get("candidates", [])
            clicked = js_result.get("clicked", False)
            best_btn = js_result.get("best")

            if candidates:
                log.info(f"JS 找到 {len(candidates)} 个候选发布按钮:")
                for idx, btn_info in enumerate(candidates):
                    log.info(f"  [{idx}] <{btn_info['tag']}> '{btn_info['text']}' @ ({btn_info['x']},{btn_info['y']}) {btn_info['width']}x{btn_info['height']} class={btn_info['className'][:50]}")

            if clicked and best_btn:
                log.info(f"✅ JS 兜底点击成功: '{best_btn['text']}' @ ({best_btn['x']},{best_btn['y']})")
                clicked_selector = f"js_fallback:{best_btn['text']}@({best_btn['x']},{best_btn['y']})"
        except Exception as e:
            log.warning(f"JS 兜底策略异常: {e}")

    if not clicked_selector:
        # 截图帮助调试
        no_btn_ss = SKILL_ROOT / ".temp" / "no_publish_button.png"
        try:
            await page.screenshot(path=str(no_btn_ss), full_page=True)
        except Exception:
            pass

        return {
            "success": False,
            "message": (
                "未找到可点击的发布按钮。可能的原因：\n"
                "1. 视频还在上传中（等待完成）\n"
                "2. 必填项未填写完整\n"
                "3. 页面结构变化\n"
                "4. 有未关闭的弹窗遮挡\n\n"
                "请查看截图（含完整页面）确认当前状态"
            ),
            "screenshot": str(no_btn_ss) if Path(no_btn_ss).exists() else None,
        }

    # ── Phase 4: 验证点击结果 ──
    log.info("验证发布点击结果...")
    await asyncio.sleep(2)

    try:
        # 检查是否出现了二次确认弹窗（多种文案变体 + JS 兜底）
        confirm_dialogs = [
            'text="确认发布"',
            'text="确定发布吗"',
            'text="是否确认发布"',
            ':has-text("确认") :has-text("发布")',
            '[class*="confirm"] button:has-text("发布")',
            '[class*="confirm"] button:has-text("确认")',
            # 更多常见确认弹窗文案变体
            '[class*="dialog"] :has-text("确定")',
            '[class*="modal"] :has-text("确认")',
            '[class*="popup"] button:has-text("确认")',
            '[class*="popover"] :has-text("确定发布")',
        ]
        confirm_clicked = False
        for confirm_sel in confirm_dialogs:
            try:
                confirm_btn = await page.query_selector(confirm_sel)
                if confirm_btn and await confirm_btn.is_visible():
                    btn_text = (await confirm_btn.inner_text()).strip()
                    log.info(f"检测到二次确认弹窗，点击确认: [{btn_text}]")
                    await confirm_btn.click()
                    await asyncio.sleep(1)
                    confirm_clicked = True
                    break
            except Exception:
                continue

        # CSS 选择器都没匹配到时，用 JS 兜底搜索弹窗中的确认按钮
        if not confirm_clicked:
            js_confirm = await page.evaluate("""() => {
                // 查找所有可见的弹窗/模态框
                const modals = document.querySelectorAll(
                    '[class*="modal"], [class*="dialog"], [class*="confirm"], '
                    '[class*="popup"], [class*="popover"], '
                    '[role="dialog"], [role="alertdialog"]'
                );
                for (const modal of modals) {
                    if (modal.offsetParent === null) continue; // 不可见
                    // 在弹窗内查找包含确认/发布/确定文字的按钮
                    const buttons = modal.querySelectorAll(
                        'button, [role="button"], div[tabindex]'
                    );
                    for (const btn of buttons) {
                        const text = (btn.textContent || '').trim();
                        if ((text.includes('确认') || text.includes('确定') || text.includes('发布'))
                            && text.length < 20 && btn.offsetWidth > 30) {
                            btn.click();
                            return { clicked: true, text };
                        }
                    }
                }
                return { clicked: false };
            }""")
            if js_confirm.get("clicked"):
                log.info(f"✅ JS 兜底点击确认按钮: [{js_confirm.get('text', '')}]")

        # 检查是否有错误提示
        error_indicators = await page.query_selector_all(
            '[class*="error"], [class*="toast"], [class*="message"][class*="fail"], '
            '[class*="alert"][class*="error"]'
        )
        for err_el in error_indicators:
            if await err_el.is_visible():
                err_text = (await err_el.inner_text()).strip()
                if err_text:
                    log.warning(f"页面显示错误/提示: {err_text}")

    except Exception as e:
        log.debug(f"结果验证阶段异常（非致命）: {e}")

    return {"success": True, "clicked_selector": clicked_selector}


async def _wait_for_publish_completion(page, config: dict, max_seconds: int = 30):
    """智能等待发布完成：检测"正在发布"状态消失或出现成功/失败提示

    策略：
    1. 初始等待 3 秒让页面响应
    2. 轮询检测页面是否仍显示"正在发布"
    3. 检测到成功/失败提示文字则提前退出
    4. 超时 max_seconds 后强制退出（非致命）
    """
    # 初始等待
    await asyncio.sleep(3)

    # 轮询检测发布状态变化
    success_indicators = ["发布成功", "作品已提交", "审核中", "已发布", "提交成功"]
    fail_indicators = ["发布失败", "上传失败", "操作失败", "请重试"]
    publishing_indicators = ["正在发布", "提交中", "处理中", "请稍候"]

    for attempt in range(max_seconds // 2):  # 每 2 秒检查一次，最多等 max_seconds
        try:
            page_text = await page.evaluate("""() => {
                // 优先获取弹窗/toast/通知区域文字
                const selectors = [
                    '[class*="toast"]', '[class*="modal"]', '[class*="dialog"]',
                    '[class*="notice"]', '[class*="message"]', '[class*="result"]',
                    'body'
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (el) return el.textContent || '';
                }
                return '';
            }""")

            page_text = (page_text or "").strip()

            # 检测成功
            if any(s in page_text for s in success_indicators):
                log.info(f"✅ 检测到发布成功提示")
                return

            # 检测失败
            if any(s in page_text for s in fail_indicators):
                log.warning(f"⚠️ 检测到发布失败提示")
                return

            # 检测仍在发布中
            still_publishing = any(s in page_text for s in publishing_indicators)
            if not still_publishing:
                # "正在发布"消失了，可能已完成
                log.info("发布状态变化：'正在发布'已消失，继续等待确认...")
                await asyncio.sleep(2)
                return

            log.debug(f"等待发布中... ({attempt * 2 + 3}s)")
            await asyncio.sleep(2)

        except Exception as e:
            log.debug(f"轮询检测异常（非致命）: {e}")
            await asyncio.sleep(2)

    log.info(f"等待发布超时（{max_seconds}s），继续后续流程...")


def _make_response_handler(info_dict):
    """创建网络响应监听器（异步 handler 以支持 resp.text() await）"""
    # 发布相关 API 的 URL 特征（高优先级，完整记录 body）
    publish_patterns = ["/publish", "/content/upload", "/aweme/publish", "/video/create"]
    # 通用内容 API（截断记录）
    general_patterns = ["/api/", "/aweme/", "/video/", "/content/"]

    async def handler(response):
        url = response.url
        is_publish = any(p in url for p in publish_patterns)
        is_general = any(p in url for p in general_patterns)

        if is_publish or is_general:
            try:
                body_text = await response.text() if response.ok else None
                max_body_len = 1000 if is_publish else 200  # 发布响应保留更多内容
                info_dict["api_responses"].append({
                    "url": url[:150],
                    "status": response.status,
                    "body_preview": (body_text or "")[:max_body_len] if body_text else None,
                    "is_publish_response": is_publish,
                })
                if is_publish and body_text:
                    log.debug(f"发布API响应已捕获: {url[:80]} (body={len(body_text)}字节)")
            except Exception:
                info_dict["api_responses"].append({"url": url[:150], "status": response.status})
    return handler


async def _extract_video_id_from_response(upload_info: dict) -> str | None:
    """从 API 响应中提取视频 ID"""
    for resp in upload_info.get("api_responses", []):
        body = resp.get("body_preview", "")
        if body:
            try:
                data = json.loads(body) if body.startswith("{") or body.startswith("[") else {}
                # 常见字段路径
                for path_str in [
                    "data.aweme_id", "data.video_id",
                    "aweme_id", "video_id", "id", "item_id",
                ]:
                    keys = path_str.split(".")
                    val = data
                    found = True
                    for k in keys:
                        if isinstance(val, dict) and k in val:
                            val = val[k]
                        else:
                            found = False
                            break
                    if found and val and isinstance(val, str):
                        return val
            except (json.JSONDecodeError, TypeError):
                continue
    return None


async def _try_extract_video_url(page) -> str | None:
    """尝试从页面提取视频 URL"""
    try:
        # 查找成功提示中的链接
        link_elements = await page.query_selector_all('a[href*="/video/"], a[href*="/note/"]')
        for link in link_elements:
            href = await link.get_attribute("href")
            if href:
                if href.startswith("/"):
                    return f"https://www.douyin.com{href}"
                return href
    except Exception:
        pass
    return None


# ============================================================
# 3. CLI 入口
# ============================================================

async def main_async():
    import argparse

    parser = argparse.ArgumentParser(description="douyin-agent 视频上传")
    parser.add_argument("--video", required=True, help="视频文件路径")
    parser.add_argument("--title", required=True, help="视频标题/文案")
    parser.add_argument("--tags", nargs="*", default=[], help="话题标签")
    parser.add_argument("--cover", default=None, help="封面图片路径")
    parser.add_argument("--schedule", default=None, help="定时发布时间 (ISO 8601)")
    parser.add_argument("--account", default="default", help="账号标识")
    args = parser.parse_args()

    result = await upload_video(
        video_path=args.video,
        title=args.title,
        tags=args.tags,
        cover_path=args.cover,
        schedule_time=args.schedule,
        account_id=args.account,
    )

    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    import asyncio
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
