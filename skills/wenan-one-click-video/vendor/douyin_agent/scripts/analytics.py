"""
数据查询模块

功能：
- 账号概览（粉丝数、总播放、涨粉趋势）
- 作品列表（标题/播放/点赞/评论/发布时间）
- 单作品详细数据
- 数据格式化输出（文字 / Markdown 表格 / HTML 图表）
- 创作者服务中心页面抓取 + API 响应拦截
"""

import asyncio
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

SKILL_ROOT = Path(__file__).parent.parent

from .utils import (
    log,
    cleanup_temp_files,
    random_delay,
    CREATOR_CENTER_URL,
    ErrorCode,
)


# ============================================================
# 1. 账号概览
# ============================================================

async def get_account_overview(account_id: str = "default", config: dict = None) -> dict:
    """
    获取账号整体数据概览

    Returns:
        {
            "success": bool,
            "account": {"nickname", "followers", ...},
            "stats": {"total_plays", "total_likes", ...},
            "trend": {...},
            "message": str (用户友好文字),
        }
    """
    from playwright.async_api import async_playwright
    from .auth import create_context_with_session

    cfg = config or {}
    async with async_playwright() as p:
        browser_or_err, context_or_err = await create_context_with_session(p, account_id=account_id, headless=False)
        if browser_or_err is None:
            return context_or_err  # error_dict

        browser = browser_or_err
        context = context_or_err

        try:
            page = await context.new_page()

            # 收集 API 响应
            api_data = []
            async def _on_resp(resp):
                url = resp.url
                if any(k in url for k in ["/user/", "/stats/", "/data/", "/overview/", "/home/"]):
                    try:
                        body = await resp.text() if resp.ok else None
                        api_data.append({"url": url[:150], "status": resp.status, "body": (body or "")[:500]})
                    except Exception:
                        pass
            page.on("response", _on_resp)

            log.info("正在获取账号概览数据...")
            await page.goto(f"{CREATOR_CENTER_URL}/creator-micro/home", wait_until="domcontentloaded", timeout=60000)
            await random_delay(cfg, 3000, 5000)

            current_url = page.url
            if "login" in current_url:
                ss = SKILL_ROOT / ".temp" / f"analytics_login_check_{account_id}.png"
                await page.screenshot(path=str(ss))
                await browser.close()
                return {
                    "success": False,
                    "error_code": "SESSION_EXPIRED",
                    "message": "登录态已过期，需要重新扫码登录。",
                    "screenshot": str(ss),
                }

            overview_ss = SKILL_ROOT / ".temp" / f"analytics_overview_{account_id}.png"
            await page.screenshot(path=str(overview_ss))

            # 从页面提取数据
            page_text = await page.inner_text("body")

            # 提取账号信息
            account_info = await _extract_account_info(page, page_text)

            # 提取统计数据
            stats = await _extract_stats_from_page(page, page_text)

            # 尝试从 API 响应补充数据
            api_stats = _extract_from_api_responses(api_data)

            # 合并（API 优先，页面兜底）
            merged_stats = {**stats, **{k: v for k, v in api_stats.items() if v}}

            result = {
                "success": True,
                "account": account_info,
                "stats": merged_stats,
                "trend": {
                    "period": "近7天",
                    "new_followers": merged_stats.get("week_new_followers", "N/A"),
                    "trend_direction": _calc_trend_direction(merged_stats),
                },
                "raw_apis": api_data[:5],  # 保留前 5 条用于调试
                "screenshot": str(overview_ss),
                "message": _format_overview_message(account_info, merged_stats),
            }

            await browser.close()
            return result

        except Exception as e:
            err_ss = SKILL_ROOT / ".temp" / f"analytics_error_{account_id}.png"
            try:
                page = await context.new_page()
                await page.screenshot(path=str(err_ss))
            except Exception:
                pass
            log.error(f"获取概览异常: {e}")
            try:
                await browser.close()
            except Exception:
                pass
            return {
                "success": False,
                "error_code": "ANALYTICS_ERROR",
                "message": f"获取数据失败: {e}",
                "screenshot": str(err_ss) if Path(err_ss).exists() else None,
            }


# ============================================================
# 2. 作品列表（P0 修复：完整实现）
# ============================================================

async def get_video_list(
    account_id: str = "default",
    config: dict = None,
    limit: int = 20,
) -> dict:
    """
    获取已发布的视频列表

    策略：
    1. 访问创作者服务中心的内容管理页
    2. 通过 API 响应拦截获取结构化数据
    3. 如果 API 拦截失败，从 DOM 解析表格/列表数据
    4. 双重策略确保能返回有效结果
    """
    from playwright.async_api import async_playwright
    from .auth import create_context_with_session

    cfg = config or {}
    videos = []

    async with async_playwright() as p:
        browser_or_err, context_or_err = await create_context_with_session(p, account_id=account_id, headless=False)
        if browser_or_err is None:
            return context_or_err

        browser = browser_or_err
        context = context_or_err

        try:
            page = await context.new_page()

            # 收集 API 响应（核心数据来源）
            video_api_data = []

            async def on_response(resp):
                url = resp.url
                # 抖音内容列表 API 特征 URL 模式（需根据实际接口变化更新）
                content_patterns = [
                    "/content/list", "/aweme/list", "/video/list",
                    "/creator/micro/content", "/content/manage",
                    "/api/v1/content", "/aweme/v1/publish/",
                ]
                # 记录所有疑似内容 API 的 URL（方便调试和更新模式）
                if any(k in url for k in ["/api/", "/aweme/", "/content/", "/video/"]):
                    matched = any(p in url for p in content_patterns)
                    if matched:
                        try:
                            body = await resp.text() if resp.ok else None
                            if body:
                                video_api_data.append({
                                    "url": url[:150],
                                    "status": resp.status,
                                    "body": body,
                                })
                                log.debug(f"API 响应已捕获: {url[:100]}")
                        except Exception:
                            pass
                    else:
                        # 未匹配到已知模式但疑似 API 的 URL，记录用于调试
                        log.debug(f"疑似内容API未匹配已知模式: {url[:100]}")

            page.on("response", on_response)

            log.info("正在获取作品列表...")
            # 访问内容管理页
            list_url = f"{CREATOR_CENTER_URL}/creator-micro/content/manage"
            await page.goto(list_url, wait_until="domcontentloaded", timeout=60000)
            await random_delay(cfg, 4000, 6000)

            # 检查登录态
            if "login" in page.url:
                ss = SKILL_ROOT / ".temp" / f"list_login_check_{account_id}.png"
                await page.screenshot(path=str(ss))
                await browser.close()
                return {
                    "success": False,
                    "error_code": "SESSION_EXPIRED",
                    "message": "登录态已过期，需要重新登录。",
                    "screenshot": str(ss),
                }

            # 等待内容加载
            await asyncio.sleep(3)

            # ── 策略 1：从 API 响应解析（优先）──
            if video_api_data:
                parsed_videos = _parse_video_list_from_apis(video_api_data)
                if parsed_videos:
                    videos.extend(parsed_videos)
                    log.info(f"从 API 响应解析到 {len(parsed_videos)} 个作品")

            # ── 策略 2：从 DOM 页面解析（兜底）──
            if not videos:
                log.info("API 未返回数据，尝试从页面 DOM 解析...")
                dom_videos = await _parse_video_list_from_dom(page)
                if dom_videos:
                    videos.extend(dom_videos)
                    log.info(f"从 DOM 解析到 {len(dom_videos)} 个作品")

            # ── 最终去重（按标题+时间联合去重）──
            if videos:
                seen_final = set()
                unique_videos = []
                for v in videos:
                    dedup_key = f"{str(v.get('title',''))[:30]}|{str(v.get('publish_time',''))[:10]}"
                    if dedup_key not in seen_final:
                        seen_final.add(dedup_key)
                        unique_videos.append(v)
                if len(unique_videos) < len(videos):
                    log.info(f"最终去重: {len(videos)} → {len(unique_videos)} 条")
                videos = unique_videos

            # 截图
            list_ss = SKILL_ROOT / ".temp" / f"video_list_{account_id}.png"
            await page.screenshot(path=str(list_ss))

            # 截断到 limit
            videos = videos[:limit]

            await browser.close()

            if not videos:
                return {
                    "success": True,
                    "videos": [],
                    "count": 0,
                    "message": (
                        "暂未获取到作品数据。可能的原因：\n"
                        "1. 账号暂无已发布的作品\n"
                        "2. 页面结构变化导致解析失败\n"
                        "3. 需要等待更长时间让页面加载\n\n"
                        f"已保存截图: {list_ss}"
                    ),
                    "screenshot": str(list_ss),
                    "_debug": {
                        "api_count": len(video_api_data),
                        "api_urls": [d["url"] for d in video_api_data[:8]],
                    },
                }

            return {
                "success": True,
                "videos": videos,
                "count": len(videos),
                "screenshot": str(list_ss),
                "message": f"共 {len(videos)} 个作品（最近发布）",
            }

        except Exception as e:
            log.error(f"获取作品列表异常: {e}")
            try:
                await browser.close()
            except Exception:
                pass
            return {
                "success": False,
                "error_code": "LIST_ERROR",
                "message": f"获取作品列表失败: {e}",
            }


def _parse_video_list_from_apis(api_responses: list[dict]) -> list[dict]:
    """从抖音后端 API 响应中解析视频列表"""
    results = []

    for api_item in api_responses:
        body_str = api_item.get("body", "")
        if not body_str:
            continue
        try:
            data = json.loads(body_str)
        except json.JSONDecodeError:
            continue

        # 抖音 API 返回格式多样，尝试多种路径
        candidates = []

        # 格式 A: { data: { aweme_list: [...] } }
        for path_expr in ["data.aweme_list", "data.list", "data.data"]:
            val = _safe_get(data, path_expr)
            if isinstance(val, list) and len(val) > 0:
                candidates = val
                break

        # 格式 B: 直接是数组
        if not candidates and isinstance(data, list):
            candidates = data

        for item in candidates:
            if not isinstance(item, dict):
                continue
            video_entry = {
                "id": item.get("item_id") or item.get("id") or item.get("aweme_id"),
                "title": _clean_text(item.get("desc") or item.get("title") or item.get("caption")),
                "play_count": _format_number(item.get("statistics", {}).get("play") or item.get("play_count")),
                "like_count": _format_number(item.get("statistics", {}).get("like_count") or item.get("like_count")),
                "comment_count": _format_number(item.get("statistics", {}).get("comment_count") or item.get("comment_count")),
                "share_count": _format_number(item.get("statistics", {}).get("share_count") or item.get("share_count")),
                "publish_time": item.get("create_time") or item.get("publish_time"),
                "status": _map_status(item.get("status") or item.get("review_status")),
                "cover_url": item.get("cover") or item.get("cover_url") or (item.get("dynamic_cover", {}) if isinstance(item.get("dynamic_cover"), dict) else None),
            }
            if video_entry["id"] and video_entry["title"]:
                results.append(video_entry)

    # 按 ID 去重
    seen_ids = set()
    unique_results = []
    for v in results:
        if v["id"] not in seen_ids:
            seen_ids.add(v["id"])
            unique_results.append(v)

    return unique_results


async def _parse_video_list_from_dom(page) -> list[dict]:
    """
    从抖音创作者中心「作品管理」页面 DOM 中解析视频列表

    页面结构（基于实际截图确认）：
    - 每个作品是一个卡片容器
    - 包含：标题、发布时间、状态(已发布)、统计数据(播放/点赞/评论/分享)
    - 缩略图上可能有时长叠加文字（如 "00:20"），需过滤掉

    策略：
    1. 用 JS 在浏览器内精确提取每个作品卡片的字段
    2. 过滤掉纯时长条目和重复项
    3. 返回结构化数据
    """
    results = []

    try:
        # 用 JS 精确提取 — 避免选择器误匹配和重复
        raw_items = await page.evaluate("""() => {
            const items = [];
            // 尝试多种可能的卡片容器选择器
            const selectors = [
                '[class*="content-list"] > [class*="item"]',
                '[class*="content-list"] [class*="card"]',
                '[class*="video-list"] [class*="item"]',
                '[class*="work-list"] > div',
                // 兜底：找包含播放/点赞文字的容器
                '[class*="manage"] [class*="item"]',
            ];

            for (const sel of selectors) {
                const els = document.querySelectorAll(sel);
                if (els.length > 0) {
                    els.forEach(el => {
                        const text = el.innerText || '';
                        // 必须包含标题特征（中文或较长文本）且不是纯时长
                        if (text.length > 10 && !/^\\d{2}:\\d{2}$/.test(text.trim())) {
                            items.push({
                                text: text,
                                html: el.innerHTML.substring(0, 2000),
                            });
                        }
                    });
                    if (items.length > 0) break; // 找到数据就停
                }
            }

            // 如果上面的选择器都没命中，用更宽松的策略（限制范围避免遍历全页）
            if (items.length === 0) {
                // 优先在主内容区域内搜索，减少遍历量
                const contentAreas = document.querySelectorAll(
                    '[class*="content"], [class*="list"], [class*="video"], '
                    '[class*="card"], [class*="table"], main, [role="main"]'
                );
                const targets = contentAreas.length > 0 ? contentAreas : [document.body];
                const seen = new Set();
                let checked = 0;
                const MAX_CHECK = 500; // 防止遍历过多元素

                targets.forEach(area => {
                    const all = area.querySelectorAll('div, section, article, li');
                    all.forEach(el => {
                        if (items.length >= 50 || checked >= MAX_CHECK) return; // 找够就停
                        checked++;
                        const t = el.innerText || '';
                        // 必须同时包含播放量和点赞特征才视为视频卡片
                        if ((t.includes('播放') || t.includes('次观看')) && (t.includes('点赞') || t.includes('评论'))
                            && t.length < 500 && t.length > 15) {
                            const key = t.trim().substring(0, 30);
                            if (!seen.has(key)) {
                                seen.add(key);
                                items.push({ text: t, html: el.innerHTML.substring(0, 2000) });
                            }
                        }
                    });
                });
                log(`DOM兜底策略：检查了 ${checked} 个元素，找到 ${items.length} 个视频卡片`);
            }
            }

            return items;
        }""")

        for idx, item in enumerate(raw_items):
            text = item.get("text", "")
            info = _extract_video_from_card_text(text)
            if info.get("title") and len(info["title"]) > 3:
                info["id"] = f"dom_{idx}"
                info["source"] = "dom_js"
                results.append(info)

        # 按标题+发布时间联合去重（更严格）
        seen_keys = set()
        unique = []
        for r in results:
            key = f"{r.get('title','')[:25]}|{r.get('publish_time','')[:10]}"
            if key not in seen_keys:
                seen_keys.add(key)
                unique.append(r)

    except Exception as e:
        log.warning(f"DOM 解析出错: {e}")
        # 最终兜底：全页面文本匹配
        try:
            body_text = await page.inner_text("body")
            results = _extract_videos_from_text(body_text)
        except Exception:
            pass

    return results


def _extract_video_from_card_text(text: str) -> dict:
    """从单个作品卡片的完整文本中提取结构化信息"""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return {}

    result = {"title": "", "play_count": "N/A", "like_count": "N/A",
              "comment_count": "N/A", "share_count": "N/A",
              "publish_time": "", "status": ""}

    # 提取标题 — 最长的非数字、非时间、非纯标签行
    for line in lines:
        stripped = line.strip()
        # 跳过纯时间格式、纯数字、短标签
        if re.match(r'^\d{2}:\d{2}$', stripped):
            continue
        if re.match(r'^[\d,.]+$', stripped):
            continue
        if stripped in ('播放', '点赞', '评论', '分享', '已发布', '审核中', '不通过'):
            continue
        # 标题通常较长（>6字符），包含中文或字母，不含纯统计标签
        if len(stripped) > 6 and not result["title"]:
            # 排除导航/按钮类文字
            skip_words = ['编辑', '删除', '设置权限', '置顶', '我知道了',
                          '新增', '共创', '模块', '管理', '搜索', '全部']
            if not any(w in stripped for w in skip_words):
                result["title"] = stripped

    # 提取日期时间 (格式: 2026年06月11日 12:09)
    date_match = re.search(
        r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{1,2}:\d{2})', text)
    if date_match:
        result["publish_time"] = f"{date_match.group(1)}-{date_match.group(2).zfill(2)}-{date_match.group(3).zfill(2)} {date_match.group(4)}"

    # 提取状态
    if '已发布' in text:
        result["status"] = "已发布"
    elif '审核中' in text:
        result["status"] = "审核中"
    elif '不通过' in text:
        result["status"] = "不通过"

    # 提取统计数据 — 匹配 "播放 123"、"点赞 456" 等
    play_match = re.search(r'播放\s*(\d+\.?\d*[万亿w]?)', text)
    if play_match:
        result["play_count"] = play_match.group(1)

    like_match = re.search(r'点赞\s*(\d+\.?\d*[万亿w]?)', text)
    if like_match:
        result["like_count"] = like_match.group(1)

    comment_match = re.search(r'评论\s*(\d+\.?\d*[万亿w]?)', text)
    if comment_match:
        result["comment_count"] = comment_match.group(1)

    share_match = re.search(r'分享\s*(\d+\.?\d*[万亿w]?)', text)
    if share_match:
        result["share_count"] = share_match.group(1)

    return result



def _extract_videos_from_text(text: str) -> list[dict]:
    """
    P0 修复实现 — 从页面文本中用多策略提取视频数据

    匹配模式：
    - "标题... 1.2万播放  3456点赞  2026-06-10"
    - "【标题】播放: 5.6w 点赞: 1234"
    - 表格风格的行列数据
    """
    results = []

    # 清理文本
    text = re.sub(r'\s+', ' ', text).strip()

    # 模式 1：带分隔符的行 "标题 | 1.2万 | 3456 | 2026-06-10"
    pattern1 = r'([^\n|]{3,80})\s*[|\s]+\s*(\d+\.?\d*[万亿w]?)\s*[|\s]+\s*(\d+\.?\d*[万亿w]?)'
    matches = re.findall(pattern1, text, re.I)
    for m in matches:
        title_raw, plays, likes = m
        clean_title = title_raw.strip().rstrip('|').strip()
        if clean_title and not re.match(r'^[\d.]+$', clean_title):
            results.append({
                "id": f"text_{len(results)}",
                "title": clean_title,
                "play_count": plays if plays else "N/A",
                "like_count": likes if likes else "N/A",
                "comment_count": "N/A",
                "publish_time": "",
                "source": "text_pattern",
            })

    # 模式 2：连续的 "N播放 N点赞 N评论 N分享" 数字组
    if not results:
        pattern2 = r'([\u4e00-\u9fa5a-zA-Z0-9，。！？、…★☆●■□◆…~·！@#￥%&*（）—\-\"\'《》【】\s]{4,60})\s*(?:播放|Views?[：:])\s*(\d+\.?\d*[万亿w]?)\s*(?:点赞|Likes?[：:]*)\s*(\d+\.?\d*[万亿w]?)'
        matches2 = re.findall(pattern2, text, re.I)
        for m in matches2:
            t, p, l = m
            if t.strip() and len(t.strip()) > 3:
                results.append({
                    "id": f"text_{len(results)}",
                    "title": t.strip(),
                    "play_count": p if p else "N/A",
                    "like_count": l if l else "N/A",
                    "comment_count": "N/A",
                    "publish_time": "",
                    "source": "text_pattern2",
                })

    # 去重（按标题）
    seen_titles = set()
    unique = []
    for r in results:
        key = r["title"][:30]
        if key not in seen_titles:
            seen_titles.add(key)
            unique.append(r)

    return unique[:20]


def _format_number(value) -> str | None:
    """格式化数字为可读字符串"""
    if value is None:
        return None
    try:
        n = int(value)
        if n >= 100000000:
            return f"{n / 100000000:.1f}亿"
        elif n >= 10000:
            return f"{n / 10000:.1f}万"
        return str(n)
    except (ValueError, TypeError):
        return str(value)


def _clean_text(text) -> str:
    """清理文本（去除多余空白和控制字符）"""
    if not text:
        return ""
    return re.sub(r'\s+', ' ', str(text)).strip()


def _map_status(raw_status) -> str:
    """映射审核状态码为中文"""
    status_map = {
        0: "审核中", 1: "已发布", 2: "不通过", 3: "已删除",
        "pending": "审核中", "published": "已发布",
        "rejected": "审核不通过", "deleted": "已删除",
    }
    return status_map.get(str(raw_status), str(raw_status) if raw_status else "未知")


def _safe_get(data: dict, path: str, default=None):
    """安全地从嵌套字典中按路径取值"""
    keys = path.split(".")
    val = data
    for k in keys:
        if isinstance(val, dict) and k in val:
            val = val[k]
        else:
            return default
    return val


# ============================================================
# 3. 单作品详情
# ============================================================

async def get_video_detail(
    video_id: str,
    account_id: str = "default",
    config: dict = None,
    _cached_list: dict = None,
) -> dict:
    """获取单个作品的详细数据

    Args:
        _cached_list: 可选的已加载列表数据（避免重复启动浏览器）。
                      如果不传则自动调用 get_video_list 获取。
    """
    # 优先使用传入的缓存列表，避免重复浏览器操作
    if _cached_list and _cached_list.get("success"):
        list_result = _cached_list
    else:
        list_result = await get_video_list(account_id, config, limit=50)
        if not list_result.get("success"):
            return list_result

    target = None
    for v in list_result.get("videos", []):
        if str(v.get("id")) == str(video_id) or video_id in (v.get("title") or ""):
            target = v
            break

    if not target:
        return {
            "success": False,
            "error_code": ErrorCode.VIDEO_NOT_FOUND,
            "message": f"未找到 ID 为 '{video_id}' 的作品",
        }

    return {
        "success": True,
        "detail": target,
        "message": _format_single_video_message(target),
    }


# ============================================================
# 4. 数据格式化输出
# ============================================================

def format_as_text_and_table(data: dict) -> str:
    """将查询结果格式化为文字描述 + Markdown 表格"""
    lines = []
    lines.append("=" * 50)
    lines.append("  抖音数据分析报告")
    lines.append(f"  生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("=" * 50)
    lines.append("")

    # 账号信息
    if data.get("account"):
        acct = data["account"]
        nickname = acct.get("nickname", "未知账号")
        followers = acct.get("followers", "N/A")
        lines.append(f"📌 账号: {nickname}")
        lines.append(f"   粉丝: {followers}")
        lines.append("")

    # 统计摘要
    if data.get("stats"):
        st = data["stats"]
        lines.append("📊 数据概览:")
        lines.append(f"   总播放量 : {st.get('total_plays', 'N/A')}")
        lines.append(f"   总点赞数 : {st.get('total_likes', 'N/A')}")
        lines.append(f"   总评论数 : {st.get('total_comments', 'N/A')}")
        lines.append("")

    # 趋势
    if data.get("trend"):
        tr = data["trend"]
        direction = tr.get("trend_direction", "")
        emoji = "📈" if "上升" in direction else "📉" if "下降" in direction else "➡️"
        lines.append(f"{emoji} 近期趋势 ({tr.get('period', '')}): {direction}")
        lines.append(f"   新增粉丝: {tr.get('new_followers', 'N/A')}")
        lines.append("")

    # 作品列表
    if data.get("videos"):
        videos = data["videos"]
        count = len(videos)
        lines.append(f"🎬 作品列表 (共 {count} 条):")
        lines.append("")
        lines.append("| # | 标题 | 播放 | 点赞 | 评论 | 发布时间 | 状态 |")
        lines.append("|---|------|------|------|------|----------|------|")

        for i, v in enumerate(videos, 1):
            title = (v.get("title") or "")[:25]
            plays = str(v.get("play_count", "N/A"))
            likes = str(v.get("like_count", "N/A"))
            comments = str(v.get("comment_count", "N/A"))
            pub_time = str(v.get("publish_time", "-"))[:10]
            status = str(v.get("status", "-"))
            lines.append(f"| {i} | {title} | {plays} | {likes} | {comments} | {pub_time} | {status} |")

        lines.append("")

    if data.get("message"):
        lines.append(f"💡 {data['message']}")

    lines.append("=" * 50)
    return "\n".join(lines)


def generate_chart_html(data: dict) -> str:
    """生成 HTML 可视化图表"""
    videos = data.get("videos", [])
    if not videos:
        return "<p>暂无图表数据</p>"

    labels = json.dumps([f"#{i+1}" for i in range(len(videos))], ensure_ascii=False)
    plays_data = json.dumps([
        _parse_num(v.get("play_count", "0")) for v in videos
    ])
    likes_data = json.dumps([
        _parse_num(v.get("like_count", "0")) for v in videos
    ])

    titles_html = "".join(
        f"<li>{v.get('title','')[:30]}</li>" for v in videos[:10]
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>抖音数据报表</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"
        onerror="this.src='https://cdn.bootcdn.net/ajax/libs/Chart.js/4.4.0/chart.umd.min.js'"
></script>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif; background:#0f0f23; color:#e0e0e0; padding:20px; }}
.container {{ max-width:1100px; margin:0 auto; }}
h1 {{ font-size:22px; margin-bottom:20px; color:#fff; }}
.chart-wrap {{ background:#1a1a35; border-radius:12px; padding:24px; margin-bottom:20px; }}
.chart-title {{ font-size:15px; color:#888; margin-bottom:16px; }}
canvas {{ max-height:320px; }}
.video-list {{ background:#1a1a35; border-radius:12px; padding:24px; }}
.video-list h3 {{ font-size:15px; color:#888; margin-bottom:12px; }}
.video-list ol {{ padding-left:20px; color:#bbb; line-height:1.9; }}
</style></head><body>
<div class="container">
<h1>📊 抖音数据分析报告</h1>
<div class="chart-wrap">
<div class="chart-title">🎬 最近 {len(videos)} 个作品 — 播放量 vs 点赞数</div>
<canvas id="mainChart"></canvas>
</div>
<div class="video-list"><h3>作品明细</h3><ol>{titles_html}</ol></div>
</div>
<script>
new Chart(document.getElementById('mainChart'), {{
  type: 'bar',
  data: {{
    labels: {labels},
    datasets: [{{
      label:'播放量', data:{plays_data}, backgroundColor:'rgba(40,140,255,0.7)', borderRadius:4,
    }},{{
      label:'点赞数', data:{likes_data}, backgroundColor:'rgba(255,80,120,0.7)', borderRadius:4,
    }}]
  }},
  options: {{
    responsive:true, maintainAspectRatio:false,
    scales:{{ y:{{ ticks:{{color:'#888'}}, grid:{{color:'#222'}} }}, x:{{ ticks:{{color:'#888'}}, grid:{{display:false}}}} }},
    plugins:{{ legend:{{labels:{{color:'#ccc',font:{{size:13}}}}, color:'#666'}} }}
  }}
}});
</script></body></html>"""


def _parse_num(s: str) -> float:
    """将 "1.2万"/"3亿" 转换为数值"""
    if not s:
        return 0
    s = str(s).replace(",", "").strip()
    multipliers = {"万": 10000, "亿": 100000000, "w": 10000, "k": 1000}
    for suffix, mul in multipliers.items():
        if s.endswith(suffix):
            try:
                return float(s[:-1]) * mul
            except ValueError:
                return 0
    try:
        return float(s)
    except ValueError:
        return 0


# ============================================================
# 5. 内部辅助函数
# ============================================================

async def _extract_account_info(page, page_text: str) -> dict:
    """从页面提取账号基本信息"""
    info = {}
    # 昵称
    for pattern in [
        r'昵称[：:]\s*([^\n\r]{2,20})',
        r'账号名[：:]\s*([^\n\r]{2,20})',
    ]:
        match = re.search(pattern, page_text)
        if match:
            info["nickname"] = match.group(1).strip()
            break
    # 尝试 DOM 选择器
    if "nickname" not in info:
        for sel in ['[class*="nickname"]', '[class*="username"]']:
            try:
                el = await page.query_selector(sel)
                if el:
                    info["nickname"] = (await el.inner_text()).strip()[:30]
                    break
            except Exception:
                continue
    if "nickname" not in info:
        info["nickname"] = "未知"

    # 粉丝数
    fans_match = re.search(r'粉丝\s*(\d+\.?\d*[万亿]?)', page_text)
    if fans_match:
        info["followers"] = fans_match.group(1)

    return info


async def _extract_stats_from_page(page, page_text: str) -> dict:
    """从页面文本中用正则提取统计数据"""
    stats = {}
    patterns = {
        "total_plays": [r'(?:总\s*)?(?:播放量?|曝光)[：:\s]*(\d+\.?\d*[万亿w]?)', r'播放\s+(\d+\.?\d*[万亿w]?)'],
        "total_likes": [r'(?:(?:总\s*)?赞|获赞)[：:\s]*(\d+\.?\d*[万亿w]?)', r'点赞\s+(\d+\.?\d*[万亿w]?)'],
        "total_comments": [r'(?:总\s*)?评论[：:\s]*(\d+\.?\d*[万亿w]?)', r'评论\s+(\d+\.?\d*[万亿w]?)'],
        "week_new_followers": [r'(?:新增|涨粉|增粉)[^0-9]{0,6}(\d+\.?\d*[万亿w]?)', r'近\d+\s*日.*?涨[^0-9]{0,6}(\d+)'],
        "profile_views": [r'主页浏览[：:\s]*(\d+\.?\d*[万亿w]?)', r'访问量[：:\s]*(\d+\.?\d*[万亿w]?)'],
    }
    for key, pat_list in patterns.items():
        for pat in pat_list:
            match = re.search(pat, page_text, re.I)
            if match:
                stats[key] = match.group(1)
                break
    return stats


def _extract_from_api_responses(api_data: list[dict]) -> dict:
    """从 API 响应中提取统计数字"""
    stats = {}
    for item in api_data:
        body_str = item.get("body", "")
        if not body_str:
            continue
        try:
            data = json.loads(body_str)
            if isinstance(data, dict):
                for key_path, output_key in [
                    ("data.follower_count", "followers"),
                    ("data.total_like", "total_likes"),
                    ("data.total_play", "total_plays"),
                    ("data.week_new_fans", "week_new_followers"),
                ]:
                    if output_key not in stats:
                        val = _safe_get(data, key_path)
                        if val is not None:
                            stats[output_key] = _format_number(val)
        except (json.JSONDecodeError, TypeError):
            continue
    return stats


def _calc_trend_direction(stats: dict) -> str:
    """基于数据判断趋势方向"""
    new_followers = stats.get("week_new_followers", "0")
    try:
        n = _parse_num(str(new_followers))
        if n > 100:
            return "上升 🚀"
        elif n < -10:
            return "下降 ⚠️"
        else:
            return "平稳 ➡️"
    except (ValueError, TypeError):
        return "数据不足"


def _format_overview_message(acct: dict, stats: dict) -> str:
    """生成用户友好的概览描述"""
    parts = [f"账号「{acct.get('nickname','')}」的数据概览:"]
    if stats.get("total_plays"):
        parts.append(f"总播放量 {stats['total_plays']}")
    if stats.get("total_likes"):
        parts.append(f"总点赞 {stats['total_likes']}")
    if stats.get("week_new_followers"):
        parts.append(f"近7日涨粉 {stats['week_new_followers']}")
    return "\n".join(parts)


def _format_single_video_message(detail: dict) -> str:
    """生成单作品的用户友好描述"""
    t = detail.get("title", "未知作品")
    p = detail.get("play_count", "N/A")
    l = detail.get("like_count", "N/A")
    c = detail.get("comment_count", "N/A")
    s = detail.get("status", "未知")
    return (
        f"《{t}》\n"
        f"  播放: {p}  |  点赞: {l}  |  评论: {c}\n"
        f"  状态: {s}"
    )


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse
    parser = argparse.ArgumentParser(description="douyin-agent 数据查询")
    sub = parser.add_subparsers(dest="action")

    # 账号概览
    p_overview = sub.add_parser("overview", help="账号概览数据")
    p_overview.add_argument("--account", default="default")

    # 作品列表
    p_list = sub.add_parser("list", help="作品列表")
    p_list.add_argument("--account", default="default")
    p_list.add_argument("--limit", type=int, default=20)

    # 单作品详情
    p_detail = sub.add_parser("detail", help="单作品详情")
    p_detail.add_argument("--video-id", required=True)
    p_detail.add_argument("--account", default="default")

    args = parser.parse_args()

    if args.action == "overview":
        result = await get_account_overview(args.account)
        print(format_as_text_and_table(result))

    elif args.action == "list":
        result = await get_video_list(args.account, limit=args.limit)
        print(format_as_text_and_table(result))

    elif args.action == "detail":
        result = await get_video_detail(args.video_id, args.account)
        print(format_as_text_and_table(result))
    else:
        parser.print_help()


def main():
    import asyncio
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
