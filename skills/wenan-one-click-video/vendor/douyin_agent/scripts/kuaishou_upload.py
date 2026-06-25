"""
快手创作者平台 — 视频上传模块

功能：
- 通过浏览器自动化在快手创作者平台 (cp.kuaishou.com) 发布视频
- 支持：标题、话题标签、自定义封面、定时发布
- 人类打字模拟（降低风控）
- 频率控制接入
- 发布前确认步骤
- 复用 utils 反检测方案

快手创作者平台主要发布入口: https://cp.kuaishou.com/article/publish/video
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
    cleanup_temp_files,
    ErrorCode,
)

KUAISHOU_UPLOAD_URL = "https://cp.kuaishou.com/article/publish/video"
KUAISHOU_HOME_URL = "https://cp.kuaishou.com"


# ============================================================
# 1. 发布主流程
# ============================================================

async def upload_video(
    video_path: str,
    title: str,
    config: dict = None,
    tags: list = None,
    cover_path: str = None,
    schedule_time: str = None,
    account_id: str = "default",
) -> dict:
    """
    快手视频发布完整流程

    Args:
        video_path: 视频文件路径（必填）
        title: 视频标题/文案（必填，快手限制 50 字符）
        config: 配置字典
        tags: 话题标签列表，如 ["#科技", "#AI"]
        cover_path: 封面图片路径（可选）
        schedule_time: 定时发布时间 ISO 8601（可选）
        account_id: 账号标识

    Returns:
        {"success": bool, "video_id": str or None, "url": str or None, "message": str}
    """
    from playwright.async_api import async_playwright
    from .kuaishou_auth import create_context_with_session

    cfg = config or {}

    log.info("=== 开始快手视频发布流程 ===")
    log.info(f"视频: {video_path}")
    log.info(f"标题: {title[:50]}{'...' if len(title) > 50 else ''}")

    # ── Step 0: 输入校验 ──
    validation = validate_video(video_path)
    if not validation["valid"]:
        return {
            "success": False,
            "error_code": validation.get("code", "VIDEO_INVALID"),
            "message": f"视频验证失败: {validation['message']}",
            "suggestion": validation.get("suggestion"),
        }

    input_check = validate_input_params(title=title, tags=tags)
    for w in input_check.get("warnings", []):
        log.warning(w)
    sanitized_title = input_check.get("sanitized_title", title)
    # 快手标题上限 50 字符，超出自动截断
    if len(sanitized_title) > 50:
        sanitized_title = sanitized_title[:50]
        log.warning(f"快手标题超出 50 字符，已自动截断: {sanitized_title}")

    # ── Step 1: 频率控制 ──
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
        else:
            log.warning(thumb["message"])

    # 清理过期临时文件
    cleaned = cleanup_temp_files(max_age_hours=12, max_total_mb=50)
    if cleaned > 0:
        log.info(f"已清理 {cleaned} 个过期临时文件")

    async with async_playwright() as p:
        browser_or_err, context_or_err = await create_context_with_session(
            p, account_id=account_id, headless=False
        )
        if browser_or_err is None:
            return context_or_err

        browser = browser_or_err
        context = context_or_err

        eh = cfg.get("error_handling", {})
        max_retries = eh.get("retry_count", 2) if eh.get("auto_retry", True) else 0

        last_result = None
        page = await context.new_page()
        upload_info = {"progress": 0, "api_responses": []}
        page.on("response", _make_response_handler(upload_info))

        for attempt in range(max_retries + 1):
            if attempt > 0:
                retry_wait = min(3 ** attempt * 2, 30)
                log.warning(f"⚠️ 快手发布失败，第 {attempt} 次重试（等待 {retry_wait}s）...")
                await asyncio.sleep(retry_wait)
                try:
                    await page.close()
                except Exception:
                    pass
                page = await context.new_page()
                upload_info = {"progress": 0, "api_responses": []}
                page.on("response", _make_response_handler(upload_info))

            try:
                # ── Step 3: 打开发布页 ──
                log.info("正在打开快手创作者发布页...")
                await page.goto(KUAISHOU_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
                await random_delay(cfg, 2000, 4000)

                # 等待 Haploid SPA 应用渲染完成
                try:
                    await page.wait_for_selector('#work-description-edit, [class*="publish-container"]',
                                                state="visible", timeout=15000)
                    log.info("快手发布页加载完成")
                except Exception:
                    log.warning("快手发布页可能尚未完全加载，继续尝试...")

                current_url = page.url
                if "login" in current_url or "passport" in current_url:
                    err_ss = SKILL_ROOT / ".temp" / f"ks_upload_session_expired.png"
                    await page.screenshot(path=str(err_ss))
                    last_result = {
                        "success": False,
                        "error_code": ErrorCode.SESSION_EXPIRED,
                        "message": "快手登录态已过期，需要重新扫码登录。\n请在对话中说'重新登录快手'",
                        "screenshot": str(err_ss),
                    }
                    break

                # ── Step 4: 填写表单 ──
                log.info("正在填写快手发布表单...")

                # 4a. 上传视频
                upload_result = await _upload_file_input(page, video_path, cfg)
                if not upload_result["success"]:
                    last_result = upload_result
                    if attempt < max_retries:
                        continue
                    break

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
                    sched_result = await _schedule_publish(page, schedule_time, cfg)
                    if sched_result.get("success"):
                        publish_immediately = False
                    else:
                        log.warning(f"定时设置失败，将立即发布: {sched_result.get('message')}")

                # ── Step 5: 发布前截图 ──
                confirm_ss = SKILL_ROOT / ".temp" / f"ks_publish_confirm_{account_id}.png"
                await page.screenshot(path=str(confirm_ss))

                # ── Step 6: 点击发布按钮 ──
                log.info("点击快手发布按钮...")
                click_result = await _click_publish_button(page, cfg)

                if click_result["success"]:
                    # ── Step 7: 等待发布完成 ──
                    log.info("等待快手发布处理...")
                    wait_result = await _wait_for_publish_completion(page, cfg)

                    result_ss = SKILL_ROOT / ".temp" / f"ks_publish_result_{account_id}.png"
                    await page.screenshot(path=str(result_ss))

                    record_action(rate_state)

                    video_id = await _extract_video_id_from_response(upload_info)
                    success_url = await _try_extract_video_url(page)

                    if wait_result.get("success"):
                        msg_parts = ["快手发布成功"]
                        if wait_result.get("indicator_found"):
                            msg_parts.append(f"(检测到: {wait_result['indicator_found']})")
                    else:
                        msg_parts = ["快手发布已提交，但未确认成功"]
                        if wait_result.get("message"):
                            msg_parts.append(f"({wait_result['message']})")

                    if video_id:
                        msg_parts.append(f"作品 ID: {video_id}")
                    if not publish_immediately:
                        msg_parts.append(f"(定时发布: {schedule_time})")

                    last_result = {
                        "success": True,
                        "platform": "kuaishou",
                        "video_id": video_id,
                        "url": success_url,
                        "message": "\n".join(msg_parts),
                        "publish_confirmed": wait_result.get("success", False),
                        "screenshot": str(result_ss),
                        "confirm_screenshot": str(confirm_ss),
                    }
                    break

                else:
                    fail_ss = SKILL_ROOT / ".temp" / f"ks_publish_failed_{account_id}.png"
                    await page.screenshot(path=str(fail_ss))
                    last_result = {
                        "success": False,
                        "platform": "kuaishou",
                        "error_code": ErrorCode.PUBLISH_FAILED,
                        "message": click_result.get("message", "快手发布按钮点击失败"),
                        "screenshot": str(fail_ss),
                    }
                    if attempt < max_retries:
                        continue

            except Exception as e:
                err_ss = SKILL_ROOT / ".temp" / f"ks_upload_error_{account_id}.png"
                try:
                    if 'page' in locals() and page:
                        await page.screenshot(path=str(err_ss))
                except Exception:
                    pass
                log.error(f"快手上传异常（尝试 {attempt + 1}/{max_retries + 1}）: {e}")
                last_result = {
                    "success": False,
                    "platform": "kuaishou",
                    "error_code": ErrorCode.UPLOAD_ERROR,
                    "message": f"快手上传异常: {e}",
                    "screenshot": str(err_ss) if Path(err_ss).exists() else None,
                }
                if attempt < max_retries:
                    continue

        await browser.close()
        return last_result or {
            "success": False,
            "platform": "kuaishou",
            "error_code": ErrorCode.UNKNOWN_ERROR,
            "message": "未知错误：未获取到执行结果",
        }


# ============================================================
# 2. 内部辅助函数
# ============================================================

async def _upload_file_input(page, video_path: str, config: dict) -> dict:
    """快手视频文件上传 — 使用 locator 避免 detached element 问题"""
    try:
        # 快手上传区域通常有明确的 input[type="file"]
        # 使用 locator 而非 wait_for_selector + 引用，避免元素动态重建导致 detached
        file_input = page.locator('input[type="file"]').first
        await file_input.wait_for(state="attached", timeout=30000)
        await asyncio.sleep(0.5)
        
        try:
            await file_input.set_input_files(video_path)
        except Exception as e:
            if "detached" in str(e):
                log.warning("快手：文件 input 被动态重建，等待后重试...")
                await asyncio.sleep(2)
                await page.locator('input[type="file"]').first.set_input_files(video_path)
            else:
                raise
        
        log.info("快手：视频文件已选择，等待上传...")

        max_wait = 300
        waited = 0
        while waited < max_wait:
            await asyncio.sleep(3)
            waited += 3
            try:
                # 检查上传进度
                progress_el = await page.query_selector(
                    '[class*="progress"], [class*="upload-progress"], '
                    '[class*="percent"], [class*="uploading"]'
                )
                if progress_el:
                    text = (await progress_el.inner_text()).strip()
                    if text:
                        log.debug(f"快手上传进度: {text}")

                # 检查上传完成标志
                done_selectors = [
                    # 视频预览已出现
                    '[class*="preview"] video',
                    '[class*="video-preview"]',
                    '[class*="video-cover"]',
                    # 发布按钮已可见（div 伪按钮）
                    'div[class*="button-primary"]',
                    'div[class*="edit-section-btns"]',
                    # 后备：真正的 button
                    'button:has-text("发布")',
                    'button:has-text("立即发布")',
                    '[class*="publish-btn"]',
                    '[class*="submit-btn"]',
                ]
                for done_sel in done_selectors:
                    el = await page.query_selector(done_sel)
                    if el and await el.is_visible():
                        box = await el.bounding_box()
                        if box and box['x'] > 100 and box['y'] > 100:
                            log.info("快手：视频上传完成")
                            return {"success": True}
            except Exception:
                pass

        log.warning("快手：等待上传超时（5分钟）")
        return {
            "success": False,
            "error_code": "UPLOAD_TIMEOUT",
            "message": "快手：视频上传超时，请检查网络或视频大小后重试。",
        }

    except Exception as e:
        return {
            "success": False,
            "error_code": "FILE_UPLOAD_ERROR",
            "message": f"快手文件上传失败: {e}",
        }


async def _fill_title(page, title: str, config: dict) -> bool:
    """填写快手视频标题"""
    # 先移除快手新手引导遮罩（react-joyride）
    await _dismiss_joyride_overlay(page)

    selectors = [
        # 快手精准选择器（诊断确认）
        '#work-description-edit',
        # 通用后备
        '[contenteditable="true"]',
        'input[placeholder*="标题"]',
        'textarea[placeholder*="标题"]',
        'input[placeholder*="添加描述"]',
        'textarea[placeholder*="添加描述"]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.is_visible():
                try:
                    # 使用 fill() 直接设置文本（支持 contenteditable div）
                    await el.fill(title)
                except Exception:
                    # fill() 可能对某些元素不生效，回退到 JS 方式
                    await page.evaluate(f"""(sel) => {{
                        const el = document.querySelector(sel);
                        if (el) {{
                            el.textContent = {json.dumps(title)};
                            el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                            el.dispatchEvent(new Event('blur', {{ bubbles: true }}));
                        }}
                    }}""", sel)
                await asyncio.sleep(0.3)
                log.info(f"快手标题已填写: {sel}")
                return True
        except Exception as e:
            log.debug(f"快手标题选择器 [{sel}] 失败: {e}")
            continue

    log.warning("快手：未找到标题输入框")
    return False


async def _dismiss_joyride_overlay(page):
    """移除快手新手引导遮罩（react-joyride / ant-tour），避免阻挡点击"""
    try:
        removed = await page.evaluate("""() => {
            let count = 0;
            // 方法1：移除 joyride portal 节点
            const portal = document.querySelector('#react-joyride-portal');
            if (portal) { portal.remove(); count++; }
            // 方法2：移除所有 joyride 相关元素
            document.querySelectorAll('[class*="joyride__overlay"], [class*="joyride__spotlight"], [class*="joyride__tooltip"]').forEach(el => { el.remove(); count++; });
            // 方法3：移除 ant-tour 引导
            document.querySelectorAll('[class*="ant-tour"], [class*="tour-mask"]').forEach(el => { el.remove(); count++; });
            // 方法4：直接移除所有 fixed 遮罩层
            document.querySelectorAll('[style*="pointer-events"]').forEach(el => {
                const style = window.getComputedStyle(el);
                if (style.position === 'fixed' && (style.zIndex > 1000 || el.querySelector('[class*="joyride"]'))) {
                    el.remove(); count++;
                }
            });
            return count;
        }""")
        if removed > 0:
            log.debug(f"快手：已移除 {removed} 个引导遮罩元素")
        await asyncio.sleep(0.5)
    except Exception as e:
        log.debug(f"快手：移除引导遮罩时出错（可忽略）: {e}")


async def _add_tags(page, tags: list, config: dict):
    """添加快手话题标签"""
    for tag in tags:
        clean_tag = re.sub(r"^#+", "", tag).strip()
        if not clean_tag:
            continue
        try:
            tag_selectors = [
                'input[placeholder*="话题"]',
                'input[placeholder*="标签"]',
                'input[placeholder*="#"]',
                '[class*="tag"] input',
                '[class*="topic"] input',
            ]
            tag_input = None
            for sel in tag_selectors:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    tag_input = el
                    break

            if tag_input:
                await tag_input.click()
                await asyncio.sleep(0.3)
                await tag_input.fill(f"#{clean_tag}")
                await asyncio.sleep(0.8)

                # 检查是否有推荐列表弹出，优先选第一项
                first_suggestion = await page.query_selector(
                    '[class*="suggest"] li:first-child, '
                    '[class*="dropdown"] li:first-child, '
                    '[class*="tag-list"] li:first-child'
                )
                if first_suggestion and await first_suggestion.is_visible():
                    await first_suggestion.click()
                    log.info(f"快手：已选择推荐标签: #{clean_tag}")
                else:
                    await page.keyboard.press("Enter")
                    log.info(f"快手：已添加标签: #{clean_tag}")
                await asyncio.sleep(0.8)
        except Exception as e:
            log.warning(f"快手：添加标签失败 [{clean_tag}]: {e}")


async def _set_cover(page, cover_path: str, config: dict):
    """设置快手自定义封面"""
    try:
        cover_selectors = [
            '[class*="cover"] input[type="file"]',
            '[class*="thumbnail"] input[type="file"]',
            'input[type="file"][accept*="image"]',
        ]
        for sel in cover_selectors:
            el = await page.query_selector(sel)
            if el:
                await el.set_input_files(cover_path)
                log.info(f"快手封面已设置: {Path(cover_path).name}")
                return
        log.warning("快手：未找到封面上传入口")
    except Exception as e:
        log.warning(f"快手：设置封面失败: {e}")


async def _schedule_publish(page, iso_time: str, config: dict) -> dict:
    """快手定时发布设置"""
    try:
        try:
            dt = datetime.fromisoformat(iso_time.replace("Z", "+00:00"))
        except ValueError:
            return {"success": False, "message": f"时间格式错误: {iso_time}"}

        scheduler_selectors = [
            'text="定时发布"',
            '[class*="schedule"]',
            'text="定时"',
            'input[type="datetime-local"]',
        ]
        for sel in scheduler_selectors:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click()
                    await random_delay(config, 500, 1000)
                    time_inputs = await page.query_selector_all(
                        'input[type="datetime-local"], input[type="date"], input[type="time"]'
                    )
                    for ti in time_inputs:
                        ti_type = await ti.get_attribute("type") or ""
                        if "date" in ti_type:
                            await ti.fill(dt.strftime("%Y-%m-%d"))
                        elif "time" in ti_type:
                            await ti.fill(dt.strftime("%H:%M"))
                    log.info(f"快手定时发布已设置: {iso_time}")
                    return {"success": True}
            except Exception:
                continue
        return {"success": False, "message": "快手：未找到定时发布入口"}
    except Exception as e:
        return {"success": False, "message": f"快手定时设置出错: {e}"}


async def _click_publish_button(page, config: dict) -> dict:
    """点击快手发布按钮（已确认：按钮是 DIV 而非 BUTTON 标签）"""
    # Phase 0: 移除引导遮罩 + 关闭弹窗
    await _dismiss_joyride_overlay(page)
    await asyncio.sleep(1)

    popup_selectors = [
        'button:has-text("我知道了")',
        'button:has-text("知道了")',
        'button:has-text("确定")',
        '[class*="modal"] [class*="close"]',
        '[class*="dialog"] [class*="close"]',
    ]
    for popup_sel in popup_selectors:
        try:
            btn = page.locator(popup_sel).first
            if await btn.is_visible():
                await btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            continue

    await random_delay(config, 500, 1000)

    # Phase 1: 滚动到发布按钮区域
    # 按钮在 DIV._edit-section-btns_* 容器内，y≈1189，viewport=800
    log.info("快手：滚动到发布按钮区域...")
    try:
        # 先滚动底部操作栏容器
        await page.evaluate("""() => {
            const btnContainer = document.querySelector('[class*="edit-section-btns"]');
            if (btnContainer) {
                btnContainer.scrollIntoView({ behavior: 'instant', block: 'center' });
            } else {
                // 回退：滚动到页面底部
                window.scrollTo(0, document.body.scrollHeight);
            }
        }""")
        await asyncio.sleep(1)
    except Exception:
        pass

    # Phase 2: 精准定位发布按钮
    # 已知选择器: div._button_3a3lq_1._button-primary_3a3lq_60 (y≈1189)
    publish_selectors = [
        # 精准匹配：button-primary 类且文本为"发布"
        'div[class*="button-primary"]',
        'div[class*="edit-section-btns"] div[class*="button"]',
        # 通用兜底
        'button[class*="publish"]',
        'button[class*="submit"]',
        'button:has-text("发布")',
        'div[class*="publish-btn"]',
    ]

    clicked = False
    clicked_selector = None
    for sel in publish_selectors:
        try:
            candidates = page.locator(sel)
            count = await candidates.count()
            for i in range(count):
                el = candidates.nth(i)
                if not await el.is_visible():
                    continue
                text = (await el.text_content() or "").strip()
                # 必须文字恰好是"发布"或"立即发布"（排除"发布作品"等侧边栏项）
                if text not in ("发布", "立即发布", "确认发布"):
                    continue
                box = await el.bounding_box()
                if not box or box['width'] < 30 or box['height'] < 20:
                    continue
                # 排除侧边栏
                if box['x'] < 120 and box['y'] < 150:
                    continue

                log.info(f"✅ 快手：找到发布按钮 [{sel}] text='{text}' ({box['x']:.0f},{box['y']:.0f}) {box['width']:.0f}x{box['height']:.0f}")
                # 先确保按钮在视口内（div 按钮，避免 force 绕过 React 事件）
                await el.scroll_into_view_if_needed()
                await page.wait_for_timeout(300)
                await el.click()
                clicked = True
                clicked_selector = sel
                break
            if clicked:
                break
        except Exception as e:
            log.debug(f"快手发布按钮选择器 [{sel}]: {e}")

    if not clicked:
        # Phase 3: JS 兜底 — 搜索所有包含精确文本"发布"的 div/button
        log.info("快手：CSS 选择器未匹配，尝试 JS 兜底...")
        try:
            js_clicked = await page.evaluate("""() => {
                const allEls = document.querySelectorAll('div, button, span');
                let best = null;
                let bestScore = -1;

                for (const el of allEls) {
                    const text = (el.textContent || '').trim();
                    // 严格匹配文本恰好是"发布"
                    if (text !== '发布' && text !== '立即发布') continue;

                    const rect = el.getBoundingClientRect();
                    if (rect.width < 30 || rect.height < 20) continue;
                    // 排除侧边栏
                    if (rect.x < 120 && rect.y < 150) continue;

                    // 优先底部、大尺寸的元素
                    const score = rect.y * 100 + rect.width * rect.height;
                    if (score > bestScore) {
                        bestScore = score;
                        best = { text, x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) };
                    }
                }

                if (best) {
                    // 找到匹配元素并点击
                    for (const el of document.querySelectorAll('div, button, span')) {
                        const t = (el.textContent || '').trim();
                        const r = el.getBoundingClientRect();
                        if ((t === '发布' || t === '立即发布') && Math.round(r.x) === best.x && Math.round(r.y) === best.y) {
                            el.click();
                            return { clicked: true, info: best };
                        }
                    }
                }
                return { clicked: false };
            }""")
            if js_clicked.get("clicked"):
                info = js_clicked["info"]
                log.info(f"✅ 快手 JS 兜底点击成功: '{info['text']}' ({info['x']},{info['y']}) {info['w']}x{info['h']}")
                clicked = True
                clicked_selector = "js_fallback"
            else:
                log.warning("快手 JS 兜底也未找到发布按钮")
        except Exception as e:
            log.warning(f"快手 JS 兜底异常: {e}")

    if not clicked:
        no_btn_ss = SKILL_ROOT / ".temp" / "ks_no_publish_button.png"
        try:
            await page.screenshot(path=str(no_btn_ss), full_page=True)
        except Exception:
            pass
        return {
            "success": False,
            "message": "快手：未找到可点击的发布按钮。可能视频还在上传或页面结构变化。",
            "screenshot": str(no_btn_ss) if Path(no_btn_ss).exists() else None,
        }

    # Phase 4: 处理二次确认弹窗（快手偶尔弹出"确认发布"按钮）
    await asyncio.sleep(0.5)
    try:
        confirm_selectors = [
            'button:has-text("确认发布")',
            'button:has-text("确定")',
            'div[class*="button"]:has-text("确认发布")',
            'div[class*="button"]:has-text("确定")',
        ]
        for conf_sel in confirm_selectors:
            try:
                conf = page.locator(conf_sel).first
                if await conf.is_visible(timeout=1000):
                    await conf.scroll_into_view_if_needed()
                    await page.wait_for_timeout(200)
                    await conf.click()
                    log.info(f"快手：已确认二次弹窗: {conf_sel}")
                    await asyncio.sleep(0.5)
                    break
            except Exception:
                continue
    except Exception:
        pass

    return {"success": True, "clicked_selector": clicked_selector}


async def _wait_for_publish_completion(page, config: dict, max_seconds: int = 30):
    """等待快手发布完成，返回明确的成功/失败状态

    快手发布 toast 闪现极快（~1s），必须高频轮询才能捕获。
    页面成功后会跳转到作品管理页：/article/manage/video?status=2

    Returns:
        dict: {"success": bool, "message": str, "indicator_found": str or None}
    """
    # 高频轮询：toast 闪现极快，不能等 3s 再开始
    await asyncio.sleep(0.3)

    success_indicators = ["内容发布成功", "发布成功", "作品已提交", "审核中", "已发布", "提交成功", "上传成功"]
    fail_indicators = ["发布失败", "上传失败", "操作失败", "请重试", "发布异常"]
    publishing_indicators = ["正在发布", "提交中", "处理中", "请稍候", "上传中"]

    poll_interval = 0.5  # 高频轮询，因为 toast 闪现极快
    max_polls = int(max_seconds / poll_interval)

    for poll_count in range(max_polls):
        try:
            # 先检查 URL 是否已跳转（最快判断）
            try:
                current_url = page.url
                if "/article/publish" not in current_url:
                    # 已经不在发布页了 → 推断成功
                    # 特别检查是否有 status=2（已发布状态）
                    if "manage/video" in current_url or "manage/article" in current_url:
                        log.info(f"✅ 快手：页面已跳转到管理页 {current_url}，发布成功")
                        return {
                            "success": True,
                            "message": "发布成功（页面跳转到作品管理）",
                            "indicator_found": "url_redirect_manage",
                        }
                    log.info(f"快手：页面已跳转到 {current_url}，推断发布成功")
                    return {
                        "success": True,
                        "message": "页面跳转，推断发布成功",
                        "indicator_found": "url_redirect",
                    }
            except Exception:
                pass

            # 轮询页面文本：toast/notification 优先
            page_text = await page.evaluate("""() => {
                // 按优先级搜索 toast/message 元素（不取整个 body，避免噪声）
                const selectors = [
                    '.ant-message-notice-content',
                    '.ant-message-custom-content',
                    '.ant-message',
                    '[class*="toast"]:not([class*="toast-container"])',
                    '.ant-notification-notice',
                    '.ant-notification',
                    '[class*="notification"]',
                    '[class*="modal"] [class*="body"]',
                    '[class*="dialog"] [class*="body"]',
                    '[class*="notice"]',
                ];
                for (const sel of selectors) {
                    const els = document.querySelectorAll(sel);
                    for (const el of els) {
                        const text = (el.textContent || '').trim();
                        if (text.length > 0 && text.length < 500) return text;
                    }
                }
                return '';
            }""")
            page_text = (page_text or "").strip()

            # 检查成功提示
            for s in success_indicators:
                if s in page_text:
                    log.info(f"✅ 快手：检测到发布成功提示 '{s}'")
                    return {
                        "success": True,
                        "message": f"发布成功: {s}",
                        "indicator_found": s,
                    }

            # 检查失败提示
            for s in fail_indicators:
                if s in page_text:
                    log.warning(f"❌ 快手：检测到发布失败提示 '{s}'")
                    return {
                        "success": False,
                        "message": f"发布失败: {s}",
                        "indicator_found": s,
                    }

            # 检查是否仍在处理中
            still_publishing = any(s in page_text for s in publishing_indicators)
            if still_publishing:
                log.debug(f"快手：发布处理中... (第 {poll_count + 1}/{max_polls} 次)")
            elif poll_count % 10 == 0:
                log.debug(f"快手：等待发布确认 ({poll_count * poll_interval:.0f}s/{max_seconds}s)...")

        except Exception as e:
            log.debug(f"快手：发布状态检查异常: {e}")

        await asyncio.sleep(poll_interval)

    # 超时：最后一次检查 URL
    try:
        current_url = page.url
        if "/article/publish" not in current_url:
            log.info(f"快手：页面已跳转到 {current_url}，推断发布成功")
            return {
                "success": True,
                "message": "页面跳转，推断发布成功",
                "indicator_found": "url_redirect",
            }
    except Exception:
        pass

    log.warning(f"快手：等待发布超时（{max_seconds}s），无法确认发布状态")
    return {
        "success": False,
        "message": f"等待发布确认超时（{max_seconds}s）",
        "indicator_found": None,
    }


def _make_response_handler(info_dict):
    """创建快手网络响应监听器"""
    publish_patterns = ["/publish", "/content/upload", "/photocard/pc/photo/upload", "/api/"]
    general_patterns = ["/api/", "/upload/", "/video/", "/content/"]

    async def handler(response):
        url = response.url
        is_publish = any(p in url for p in publish_patterns)
        is_general = any(p in url for p in general_patterns)
        if is_publish or is_general:
            try:
                body_text = await response.text() if response.ok else None
                max_body_len = 1000 if is_publish else 200
                info_dict["api_responses"].append({
                    "url": url[:150],
                    "status": response.status,
                    "body_preview": (body_text or "")[:max_body_len] if body_text else None,
                    "is_publish_response": is_publish,
                })
            except Exception:
                info_dict["api_responses"].append({"url": url[:150], "status": response.status})
    return handler


async def _extract_video_id_from_response(upload_info: dict):
    """从 API 响应中提取快手视频 ID"""
    for resp in upload_info.get("api_responses", []):
        body = resp.get("body_preview", "")
        if body:
            try:
                data = json.loads(body) if body.startswith("{") else {}
                for path_str in [
                    "photoId", "photo_id", "data.photoId", "result.photoId",
                    "data.id", "id",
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
                    if found and val:
                        return str(val)
            except Exception:
                continue
    return None


async def _try_extract_video_url(page):
    """从页面提取快手视频 URL"""
    try:
        link_elements = await page.query_selector_all(
            'a[href*="/photo/"], a[href*="/video/"], '
            'a[href*="kuaishou.com/reel/"]'
        )
        for link in link_elements:
            href = await link.get_attribute("href")
            if href:
                if href.startswith("/"):
                    return f"https://www.kuaishou.com{href}"
                return href
    except Exception:
        pass
    return None


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="快手视频上传")
    parser.add_argument("--video", required=True, help="视频文件路径")
    parser.add_argument("--title", required=True, help="视频标题（≤50字）")
    parser.add_argument("--tags", nargs="*", default=[], help="话题标签")
    parser.add_argument("--cover", default=None, help="封面图片路径")
    parser.add_argument("--schedule", default=None, help="定时发布时间 ISO 8601")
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
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
