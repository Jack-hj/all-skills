"""
微信视频号 — 视频上传模块

功能：
- 通过浏览器自动化在视频号创作者平台发布视频
- 目标平台: channels.weixin.qq.com/platform/post/create
- 支持：标题、话题标签、自定义封面、定时发布
- 人类打字模拟（降低风控）
- 频率控制接入

视频号特殊说明：
- 视频号对爬虫检测较为严格，stealth 模式尤为重要
- 发布后需等待微信审核（通常 1-2 小时）
- 标题/描述限制 1000 字符（实际建议 ≤ 200 字符）
- 单次最大视频大小 2GB，时长最长 20 分钟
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

CHANNELS_UPLOAD_URL = "https://channels.weixin.qq.com/platform/post/create"
CHANNELS_HOME_URL = "https://channels.weixin.qq.com"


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
    视频号视频发布完整流程

    Args:
        video_path: 视频文件路径（必填）
        title: 视频描述/标题（必填，建议 ≤ 200 字）
        config: 配置字典
        tags: 话题标签列表，如 ["#科技", "#AI"]
        cover_path: 封面图片路径（可选）
        schedule_time: 定时发布时间 ISO 8601（可选）
        account_id: 账号标识

    Returns:
        {"success": bool, "video_id": str or None, "url": str or None, "message": str}
    """
    from playwright.async_api import async_playwright
    from .channels_auth import create_context_with_session

    cfg = config or {}

    log.info("=== 开始视频号发布流程 ===")
    log.info(f"视频: {video_path}")
    log.info(f"描述: {title[:80]}{'...' if len(title) > 80 else ''}")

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
    # 视频号描述上限（实际显示约 200 字，超出后折叠）
    if len(sanitized_title) > 1000:
        sanitized_title = sanitized_title[:1000]
        log.warning("视频号描述已截断至 1000 字符")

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
        log.info("未提供封面，自动截取...")
        thumb = generate_thumbnail(video_path)
        if thumb["success"]:
            final_cover = thumb["path"]
        else:
            log.warning(thumb["message"])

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
                log.warning(f"⚠️ 视频号发布失败，第 {attempt} 次重试（等待 {retry_wait}s）...")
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
                log.info("正在打开视频号发布页...")
                await page.goto(CHANNELS_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
                await random_delay(cfg, 2000, 4000)

                current_url = page.url
                if "login" in current_url or "passport" in current_url:
                    err_ss = SKILL_ROOT / ".temp" / f"wx_upload_session_expired.png"
                    await page.screenshot(path=str(err_ss))
                    last_result = {
                        "success": False,
                        "error_code": ErrorCode.SESSION_EXPIRED,
                        "message": "视频号登录态已过期，需要重新用微信扫码登录。\n请在对话中说'重新登录视频号'",
                        "screenshot": str(err_ss),
                    }
                    break

                # ── Step 4: 填写表单 ──
                log.info("填写视频号发布表单...")

                # 4a. 上传视频
                upload_result = await _upload_file_input(page, video_path, cfg)
                if not upload_result["success"]:
                    last_result = upload_result
                    if attempt < max_retries:
                        continue
                    break

                await random_delay(cfg, 2000, 4000)  # 视频号页面加载更慢，多等一会

                # 4b. 填写描述
                log.info("填写视频描述...")
                title_set = await _fill_title(page, sanitized_title, cfg)
                if not title_set:
                    log.warning("视频号：自动填写描述可能失败，请手动确认")

                await random_delay(cfg, 800, 1500)

                # 4c. 添加话题标签
                if tags:
                    log.info(f"添加话题标签: {tags}")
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
                        log.warning(f"视频号定时设置失败，将立即发布: {sched_result.get('message')}")

                # ── Step 5: 发布前截图 ──
                confirm_ss = SKILL_ROOT / ".temp" / f"wx_publish_confirm_{account_id}.png"
                await page.screenshot(path=str(confirm_ss))

                # ── Step 6: 点击发布按钮 ──
                log.info("点击视频号发布按钮...")
                click_result = await _click_publish_button(page, cfg)

                if click_result["success"]:
                    # ── Step 7: 等待发布完成 ──
                    log.info("等待视频号发布处理...")
                    await _wait_for_publish_completion(page, cfg)

                    result_ss = SKILL_ROOT / ".temp" / f"wx_publish_result_{account_id}.png"
                    await page.screenshot(path=str(result_ss))

                    record_action(rate_state)

                    video_id = await _extract_video_id_from_response(upload_info)
                    success_url = await _try_extract_video_url(page)

                    msg_parts = ["视频号发布已提交成功（等待微信审核，通常 1-2 小时）"]
                    if video_id:
                        msg_parts.append(f"作品 ID: {video_id}")
                    if not publish_immediately:
                        msg_parts.append(f"(定时发布: {schedule_time})")

                    last_result = {
                        "success": True,
                        "platform": "channels",
                        "video_id": video_id,
                        "url": success_url,
                        "message": "\n".join(msg_parts),
                        "screenshot": str(result_ss),
                        "confirm_screenshot": str(confirm_ss),
                    }
                    break

                else:
                    fail_ss = SKILL_ROOT / ".temp" / f"wx_publish_failed_{account_id}.png"
                    await page.screenshot(path=str(fail_ss))
                    last_result = {
                        "success": False,
                        "platform": "channels",
                        "error_code": ErrorCode.PUBLISH_FAILED,
                        "message": click_result.get("message", "视频号发布按钮点击失败"),
                        "screenshot": str(fail_ss),
                    }
                    if attempt < max_retries:
                        continue

            except Exception as e:
                err_ss = SKILL_ROOT / ".temp" / f"wx_upload_error_{account_id}.png"
                try:
                    if 'page' in locals() and page:
                        await page.screenshot(path=str(err_ss))
                except Exception:
                    pass
                log.error(f"视频号上传异常（尝试 {attempt + 1}/{max_retries + 1}）: {e}")
                last_result = {
                    "success": False,
                    "platform": "channels",
                    "error_code": ErrorCode.UPLOAD_ERROR,
                    "message": f"视频号上传异常: {e}",
                    "screenshot": str(err_ss) if Path(err_ss).exists() else None,
                }
                if attempt < max_retries:
                    continue

        await browser.close()
        return last_result or {
            "success": False,
            "platform": "channels",
            "error_code": ErrorCode.UNKNOWN_ERROR,
            "message": "未知错误：未获取到执行结果",
        }


# ============================================================
# 2. 内部辅助函数
# ============================================================

async def _upload_file_input(page, video_path: str, config: dict) -> dict:
    """视频号文件上传 — 使用 locator 避免 detached element 问题"""
    try:
        # 先用 locator 方式而非 wait_for_selector + 引用，
        # 因为视频号页面可能在等待期间动态重建 DOM 导致元素被 detached
        file_input = page.locator('input[type="file"]').first
        
        # 等待元素出现在 DOM 中（attached 即可，不需要 visible）
        await file_input.wait_for(state="attached", timeout=30000)
        
        # 短暂延迟确保元素稳定
        await asyncio.sleep(1)
        
        # locator 方式每次操作都重新查询，不会因元素被重建而报 detached
        try:
            await file_input.set_input_files(video_path)
        except Exception as e:
            # 如果仍然 detached，重新等待后再试一次
            if "detached" in str(e):
                log.warning("视频号：文件 input 被动态重建，等待后重试...")
                await asyncio.sleep(2)
                await page.locator('input[type="file"]').first.set_input_files(video_path)
            else:
                raise
        
        log.info("视频号：视频文件已选择，等待上传...")

        max_wait = 300
        waited = 0
        while waited < max_wait:
            await asyncio.sleep(3)
            waited += 3
            try:
                # 检查进度
                progress_el = await page.query_selector(
                    '[class*="progress"], [class*="upload-progress"], '
                    '[class*="percent"]'
                )
                if progress_el:
                    text = (await progress_el.inner_text()).strip()
                    if text:
                        log.debug(f"视频号上传进度: {text}")

                # 检查上传完成 —— 视频号特有：发布按钮变为可用
                done_selectors = [
                    'button:has-text("发表"):not([disabled])',
                    'button:has-text("发布"):not([disabled])',
                    '[class*="submit-btn"]:not([disabled])',
                    '[class*="publish-btn"]:not([disabled])',
                    # 视频预览出现
                    '[class*="video-wrap"] video',
                    '[class*="preview-video"]',
                ]
                for done_sel in done_selectors:
                    el = await page.query_selector(done_sel)
                    if el and await el.is_visible():
                        box = await el.bounding_box()
                        if box and box.get('x', 0) > 50:
                            log.info("视频号：视频上传完成")
                            return {"success": True}
            except Exception:
                pass

        log.warning("视频号：等待上传超时")
        return {
            "success": False,
            "error_code": "UPLOAD_TIMEOUT",
            "message": "视频号：视频上传超时，请检查网络或视频大小后重试。",
        }

    except Exception as e:
        return {
            "success": False,
            "error_code": "FILE_UPLOAD_ERROR",
            "message": f"视频号文件上传失败: {e}",
        }


async def _fill_title(page, title: str, config: dict) -> bool:
    """填写视频号描述文字"""
    selectors = [
        'textarea[placeholder*="描述"]',
        'textarea[placeholder*="请输入描述"]',
        '[class*="input-editor"] textarea',
        '[class*="desc-editor"] textarea',
        'div[contenteditable="true"]',
        '[class*="post-desc"] textarea',
        'textarea',
    ]
    for sel in selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                await el.click()
                await page.keyboard.press("Control+a")
                await asyncio.sleep(0.2)
                for char in title:
                    await page.keyboard.type(char, delay=random.randint(50, 120))
                    if random.random() < 0.02:
                        await asyncio.sleep(random.uniform(0.2, 0.5))
                log.info(f"视频号描述已填写: {sel}")
                return True
        except Exception:
            continue

    # contenteditable div 兜底（视频号可能用 rich text editor）
    try:
        result = await page.evaluate("""() => {
            const editors = document.querySelectorAll('[contenteditable="true"]');
            for (const ed of editors) {
                const rect = ed.getBoundingClientRect();
                if (rect.width > 200 && rect.height > 30) {
                    ed.focus();
                    ed.textContent = '';
                    return { found: true };
                }
            }
            return { found: false };
        }""")
        if result.get("found"):
            await page.keyboard.type(title, delay=80)
            log.info("视频号：通过 contenteditable 填写描述")
            return True
    except Exception:
        pass

    log.warning("视频号：未找到描述输入框")
    return False


async def _add_tags(page, tags: list, config: dict):
    """视频号话题标签添加（通过 # 触发话题搜索）"""
    for tag in tags:
        clean_tag = re.sub(r"^#+", "", tag).strip()
        if not clean_tag:
            continue
        try:
            # 视频号标签通常通过在描述框输入 # 触发
            desc_box_selectors = [
                'textarea[placeholder*="描述"]',
                '[class*="input-editor"] textarea',
                'div[contenteditable="true"]',
                'textarea',
            ]
            desc_box = None
            for sel in desc_box_selectors:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    desc_box = el
                    break

            if desc_box:
                await desc_box.click()
                # 移动到文字末尾
                await page.keyboard.press("End")
                await asyncio.sleep(0.3)
                # 输入标签（带 # 前缀）
                await page.keyboard.type(f" #{clean_tag}", delay=80)
                await asyncio.sleep(0.8)

                # 检查是否有话题建议下拉
                suggestion = await page.query_selector(
                    '[class*="topic-list"] li:first-child, '
                    '[class*="suggestion"] li:first-child, '
                    '[class*="dropdown-item"]:first-child'
                )
                if suggestion and await suggestion.is_visible():
                    await suggestion.click()
                    log.info(f"视频号：已选择话题: #{clean_tag}")
                else:
                    await page.keyboard.press("Space")  # 确认标签
                    log.info(f"视频号：已添加标签: #{clean_tag}")
                await asyncio.sleep(0.5)
            else:
                log.warning(f"视频号：未找到描述框，无法添加标签: #{clean_tag}")
        except Exception as e:
            log.warning(f"视频号：添加标签失败 [{clean_tag}]: {e}")


async def _set_cover(page, cover_path: str, config: dict):
    """视频号自定义封面设置"""
    try:
        # 先找"选择封面"按钮
        cover_btn_selectors = [
            'text="选择封面"',
            'text="更换封面"',
            'text="自定义封面"',
            '[class*="cover-btn"]',
            '[class*="cover-select"]',
        ]
        cover_btn = None
        for sel in cover_btn_selectors:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                cover_btn = el
                break

        if cover_btn:
            await cover_btn.click()
            await asyncio.sleep(1)

        # 找封面 file input
        cover_input_selectors = [
            'input[type="file"][accept*="image"]',
            '[class*="cover"] input[type="file"]',
            '[class*="thumb"] input[type="file"]',
        ]
        for sel in cover_input_selectors:
            el = await page.query_selector(sel)
            if el:
                await el.set_input_files(cover_path)
                log.info(f"视频号封面已设置: {Path(cover_path).name}")
                await asyncio.sleep(2)
                # 确认封面选择
                confirm_selectors = ['button:has-text("确定")', 'button:has-text("保存")']
                for conf_sel in confirm_selectors:
                    conf_btn = await page.query_selector(conf_sel)
                    if conf_btn and await conf_btn.is_visible():
                        await conf_btn.click()
                        break
                return

        log.warning("视频号：未找到封面上传入口")
    except Exception as e:
        log.warning(f"视频号：设置封面失败: {e}")


async def _schedule_publish(page, iso_time: str, config: dict) -> dict:
    """视频号定时发布设置"""
    try:
        try:
            dt = datetime.fromisoformat(iso_time.replace("Z", "+00:00"))
        except ValueError:
            return {"success": False, "message": f"时间格式错误: {iso_time}"}

        scheduler_selectors = [
            'text="定时发布"',
            '[class*="schedule"]',
            'input[type="radio"] + label:has-text("定时")',
            'text="定时"',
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
                    log.info(f"视频号定时发布已设置: {iso_time}")
                    return {"success": True}
            except Exception:
                continue
        return {"success": False, "message": "视频号：未找到定时发布入口"}
    except Exception as e:
        return {"success": False, "message": f"视频号定时设置出错: {e}"}


async def _click_publish_button(page, config: dict) -> dict:
    """点击视频号发表/发布按钮"""
    # Phase 1: 关闭弹窗
    popup_selectors = [
        'button:has-text("我知道了")',
        'button:has-text("知道了")',
        '[class*="dialog"] [class*="close"]',
    ]
    for popup_sel in popup_selectors:
        try:
            btn = await page.query_selector(popup_sel)
            if btn and await btn.is_visible():
                await btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            continue

    await random_delay(config, 500, 1000)

    # Phase 2: 滚动到底部
    try:
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(1)
    except Exception:
        pass

    # Phase 3: 精确匹配视频号发表按钮
    # 注意：视频号用"发表"而非"发布"
    button_selectors = [
        # 视频号特有
        'button:has-text("发表")',
        '[class*="publish-btn"]:has-text("发表")',
        '[class*="submit"]:has-text("发表")',
        'button[class*="primary"]:has-text("发表")',
        # 通用
        'button:has-text("发布")',
        'button:has-text("立即发布")',
        '[class*="btn-primary"]:has-text("发布")',
    ]

    clicked_selector = None
    for sel in button_selectors:
        try:
            btn = await page.query_selector(sel)
            if btn and await btn.is_visible():
                box = await btn.bounding_box()
                if box and box['width'] > 10 and box['height'] > 10:
                    is_nav = box['x'] < 120 and box['y'] < 120 and box['width'] < 200
                    if is_nav:
                        continue
                    # 检查按钮是否被禁用
                    disabled = await btn.get_attribute("disabled")
                    if disabled is not None:
                        log.debug(f"视频号：按钮被禁用，跳过: {sel}")
                        continue
                    await btn.click()
                    clicked_selector = sel
                    log.info(f"✅ 视频号：已点击发表按钮: {sel}")
                    break
        except Exception as e:
            log.debug(f"视频号按钮选择失败 [{sel}]: {e}")

    if not clicked_selector:
        # JS 兜底
        log.info("视频号：CSS 选择器未匹配，尝试 JS 兜底...")
        try:
            js_result = await page.evaluate("""() => {
                const allEls = document.querySelectorAll('button, [role="button"]');
                let best = null;
                for (const el of allEls) {
                    const text = el.textContent.trim();
                    const isTarget = text === '发表' || text === '发布' || text === '立即发布';
                    if (isTarget && text.length < 20) {
                        const rect = el.getBoundingClientRect();
                        if (el.disabled) continue;
                        const isNav = rect.x < 120 && rect.y < 150 && rect.width < 200;
                        const hidden = rect.width === 0 || rect.height === 0;
                        if (!isNav && !hidden && rect.width > 30) {
                            const score = rect.y * 10 + rect.width * rect.height;
                            if (!best || score > best.score) {
                                best = { el, info: {text, x: Math.round(rect.x), y: Math.round(rect.y)}, score };
                            }
                        }
                    }
                }
                if (best) { best.el.click(); return { clicked: true, info: best.info }; }
                return { clicked: false };
            }""")
            if js_result.get("clicked"):
                info = js_result.get("info", {})
                log.info(f"✅ 视频号 JS 兜底点击: '{info.get('text')}' @ ({info.get('x')},{info.get('y')})")
                clicked_selector = "js_fallback"
        except Exception as e:
            log.warning(f"视频号 JS 兜底异常: {e}")

    if not clicked_selector:
        no_btn_ss = SKILL_ROOT / ".temp" / "wx_no_publish_button.png"
        try:
            await page.screenshot(path=str(no_btn_ss), full_page=True)
        except Exception:
            pass
        return {
            "success": False,
            "message": "视频号：未找到可点击的发表按钮。可能视频还在上传或必填项未完成。",
            "screenshot": str(no_btn_ss) if Path(no_btn_ss).exists() else None,
        }

    # Phase 4: 等待并处理可能的确认弹窗
    await asyncio.sleep(2)
    try:
        confirm_selectors = [
            'button:has-text("确定")',
            'button:has-text("确认")',
            '[class*="confirm"] button',
        ]
        for conf_sel in confirm_selectors:
            conf_btn = await page.query_selector(conf_sel)
            if conf_btn and await conf_btn.is_visible():
                await conf_btn.click()
                log.info(f"视频号：已确认弹窗")
                break
    except Exception:
        pass

    return {"success": True, "clicked_selector": clicked_selector}


async def _wait_for_publish_completion(page, config: dict, max_seconds: int = 45):
    """等待视频号发布完成（视频号响应稍慢，多等 15 秒）"""
    await asyncio.sleep(4)

    success_indicators = ["发表成功", "发布成功", "已提交", "审核中", "正在审核", "提交成功"]
    fail_indicators = ["发表失败", "发布失败", "操作失败", "请重试", "发布异常"]
    publishing_indicators = ["正在发表", "正在发布", "提交中", "处理中", "上传中"]

    for _ in range(max_seconds // 2):
        try:
            page_text = await page.evaluate("""() => {
                const selectors = [
                    '[class*="toast"]', '[class*="modal"]', '[class*="dialog"]',
                    '[class*="notice"]', '[class*="tips"]', 'body'
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (el) return el.textContent || '';
                }
                return '';
            }""")
            page_text = (page_text or "").strip()

            if any(s in page_text for s in success_indicators):
                log.info("✅ 视频号：检测到发表成功提示")
                return
            if any(s in page_text for s in fail_indicators):
                log.warning("⚠️ 视频号：检测到发表失败提示")
                return
            if not any(s in page_text for s in publishing_indicators):
                log.info("视频号：发布状态变化，等待确认...")
                await asyncio.sleep(2)
                return
        except Exception:
            pass
        await asyncio.sleep(2)

    log.info(f"视频号：等待发布超时（{max_seconds}s），继续后续流程...")


def _make_response_handler(info_dict):
    """创建视频号网络响应监听器"""
    publish_patterns = ["/api/publish", "/post/create", "/api/post", "/upload"]
    general_patterns = ["/api/", "/channels/", "/platform/"]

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
    """从 API 响应中提取视频号内容 ID"""
    for resp in upload_info.get("api_responses", []):
        body = resp.get("body_preview", "")
        if body:
            try:
                data = json.loads(body) if body.startswith("{") else {}
                for path_str in [
                    "postId", "post_id", "data.postId", "data.id",
                    "objectId", "id",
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
    """从页面提取视频号内容链接"""
    try:
        link_elements = await page.query_selector_all(
            'a[href*="channels.weixin.qq.com/channel/"], '
            'a[href*="/post/"], '
            'a[href*="finder.video.qq.com"]'
        )
        for link in link_elements:
            href = await link.get_attribute("href")
            if href:
                return href
    except Exception:
        pass
    return None


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="微信视频号视频上传")
    parser.add_argument("--video", required=True, help="视频文件路径")
    parser.add_argument("--title", required=True, help="视频描述（建议 ≤200 字）")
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
