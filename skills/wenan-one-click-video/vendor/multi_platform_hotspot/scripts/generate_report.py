#!/usr/bin/env python3
"""Generate an interactive HTML report from hotspot JSON data.

Features:
- 6-platform display (weibo, zhihu, baidu, 36kr, douyin, bilibili)
- Heat value visualization with progress bars
- Real-time keyword search & platform filter
- Dark mode toggle
- One-click "选题发布" bridge to douyin-agent
- Responsive layout
"""

import json
import sys
from datetime import datetime

PLATFORM_CONFIG = {
    "weibo":   ("微博热搜", "#E6162D", "🟥"),
    "zhihu":   ("知乎热榜", "#0066FF", "🟦"),
    "baidu":   ("百度热搜", "#2932E1", "🔵"),
    "36kr":    ("36氪热榜", "#F57A25", "🟧"),
    "douyin":  ("抖音热搜", "#111111", "⬛"),
    "bilibili":("B站热门", "#FB7299", "🩷"),
}


def generate_html_report(json_path: str, output_path: str):
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    platforms = data.get("sources", [])
    platform_names = data.get("platform_names", {
        k: v[0] for k, v in PLATFORM_CONFIG.items()
    })

    # Build platform data as JSON for client-side JS
    results_json = json.dumps(data["results"], ensure_ascii=False)
    platform_colors = json.dumps(
        {k: v[1] for k, v in PLATFORM_CONFIG.items()}, ensure_ascii=False
    )
    platform_names_json = json.dumps(platform_names, ensure_ascii=False)

    # Build HTML sections
    platforms_html = _build_platform_cards(data)

    # Error section
    error_section = ""
    if data.get("errors"):
        errors_html = "\n".join(
            f'<li class="error-item"><strong>{p}</strong>: {e}</li>'
            for p, e in data["errors"].items()
        )
        error_section = (
            f'<div class="error-section"><h3>部分平台获取失败</h3>'
            f'<ul>{errors_html}</ul></div>'
        )

    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>多平台热点汇总 - {data["timestamp"]}</title>
<style>
    :root {{
        --bg: #F5F5F7;
        --card-bg: #FFFFFF;
        --text-primary: #1D1D1F;
        --text-secondary: #86868B;
        --text-muted: #AEAEB2;
        --border: #D2D2D7;
        --accent: #007AFF;
        --filter-bg: #F0F0F3;
        --hover-bg: #F5F5FA;
        --shadow-sm: 0 1px 3px rgba(0,0,0,0.06);
        --shadow-md: 0 2px 12px rgba(0,0,0,0.08);
        --shadow-lg: 0 8px 30px rgba(0,0,0,0.12);
        --transition: 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    }}

    .dark {{
        --bg: #1C1C1E;
        --card-bg: #2C2C2E;
        --text-primary: #F5F5F7;
        --text-secondary: #98989D;
        --text-muted: #636366;
        --border: #3A3A3C;
        --filter-bg: #2C2C2E;
        --hover-bg: #3A3A3C;
        --shadow-sm: 0 1px 3px rgba(0,0,0,0.3);
        --shadow-md: 0 2px 12px rgba(0,0,0,0.3);
        --shadow-lg: 0 8px 30px rgba(0,0,0,0.4);
    }}

    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "PingFang SC", "Microsoft YaHei", sans-serif;
        background: var(--bg);
        color: var(--text-primary);
        line-height: 1.6;
        padding: 20px 24px;
        transition: background var(--transition), color var(--transition);
    }}

    .container {{ max-width: 1400px; margin: 0 auto; }}

    /* ---- Header ---- */
    header {{
        text-align: center;
        margin-bottom: 32px;
        padding: 40px 24px 32px;
        background: var(--card-bg);
        border-radius: 20px;
        box-shadow: var(--shadow-md);
        position: relative;
        transition: background var(--transition), box-shadow var(--transition);
    }}
    h1 {{
        font-size: 36px;
        font-weight: 800;
        letter-spacing: -0.5px;
        margin-bottom: 6px;
    }}
    .subtitle {{
        color: var(--text-secondary);
        font-size: 14px;
        margin-bottom: 16px;
    }}

    /* ---- Controls ---- */
    .controls {{
        display: flex;
        justify-content: center;
        align-items: center;
        gap: 12px;
        flex-wrap: wrap;
        margin-top: 8px;
    }}
    .search-box {{
        position: relative;
        flex: 1;
        min-width: 200px;
        max-width: 360px;
    }}
    .search-box input {{
        width: 100%;
        padding: 10px 16px 10px 40px;
        border: 1.5px solid var(--border);
        border-radius: 24px;
        font-size: 14px;
        background: var(--card-bg);
        color: var(--text-primary);
        transition: all var(--transition);
        outline: none;
    }}
    .search-box input:focus {{
        border-color: var(--accent);
        box-shadow: 0 0 0 3px rgba(0,122,255,0.15);
    }}
    .search-icon {{
        position: absolute;
        left: 14px;
        top: 50%;
        transform: translateY(-50%);
        color: var(--text-secondary);
        pointer-events: none;
        font-size: 14px;
    }}

    .btn {{
        padding: 10px 20px;
        border: 1.5px solid var(--border);
        border-radius: 24px;
        font-size: 13px;
        font-weight: 500;
        cursor: pointer;
        background: var(--card-bg);
        color: var(--text-primary);
        transition: all var(--transition);
        white-space: nowrap;
    }}
    .btn:hover {{ background: var(--hover-bg); }}
    .btn.active {{
        background: var(--accent);
        color: #FFFFFF;
        border-color: var(--accent);
    }}
    .btn-theme {{
        width: 40px; height: 40px;
        padding: 0;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 18px;
        border-radius: 50%;
    }}

    /* ---- Stats bar ---- */
    .stats-bar {{
        display: flex;
        justify-content: center;
        gap: 24px;
        margin-bottom: 24px;
        flex-wrap: wrap;
    }}
    .stat {{
        background: var(--card-bg);
        border-radius: 12px;
        padding: 12px 20px;
        box-shadow: var(--shadow-sm);
        text-align: center;
        transition: background var(--transition);
    }}
    .stat-value {{ font-size: 22px; font-weight: 700; }}
    .stat-label {{ font-size: 12px; color: var(--text-secondary); }}

    /* ---- Grid ---- */
    .grid {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
        gap: 20px;
    }}
    .platform-card {{
        background: var(--card-bg);
        border-radius: 16px;
        padding: 20px 24px;
        box-shadow: var(--shadow-md);
        transition: all var(--transition);
        border: 1.5px solid transparent;
    }}
    .platform-card:hover {{
        transform: translateY(-2px);
        box-shadow: var(--shadow-lg);
    }}
    .platform-card.hidden {{ display: none; }}

    .card-header {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 16px;
        padding-bottom: 12px;
        border-bottom: 2px solid var(--border);
    }}
    .card-header h2 {{
        font-size: 18px;
        font-weight: 700;
    }}
    .card-count {{
        font-size: 13px;
        color: var(--text-secondary);
        background: var(--filter-bg);
        padding: 4px 12px;
        border-radius: 20px;
    }}

    /* ---- Items ---- */
    .hotspot-list {{
        display: flex;
        flex-direction: column;
        gap: 8px;
    }}
    .item {{
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 10px 12px;
        border-radius: 10px;
        transition: all var(--transition);
        position: relative;
        text-decoration: none;
        color: inherit;
    }}
    .item:hover {{
        background: var(--hover-bg);
    }}
    .item.hidden-by-search {{ display: none; }}
    .item.hidden-by-platform {{ display: none; }}

    .rank {{
        font-size: 14px;
        font-weight: 700;
        min-width: 26px;
        text-align: center;
        color: var(--text-muted);
    }}
    .rank.top1 {{ color: #FF2D55; font-size: 16px; }}
    .rank.top2 {{ color: #FF9500; }}
    .rank.top3 {{ color: #FFCC00; }}

    .title {{
        flex: 1;
        font-size: 14px;
        line-height: 1.4;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
    }}
    .item:hover .title {{
        white-space: normal;
    }}

    .heat-bar-container {{
        min-width: 60px;
        max-width: 80px;
        height: 6px;
        background: var(--filter-bg);
        border-radius: 3px;
        overflow: hidden;
        flex-shrink: 0;
    }}
    .heat-bar {{
        height: 100%;
        border-radius: 3px;
        transition: width 0.5s ease;
        opacity: 0.7;
    }}

    .heat-value {{
        font-size: 11px;
        color: var(--text-muted);
        min-width: 48px;
        text-align: right;
        flex-shrink: 0;
    }}

    .hot-badge {{
        font-size: 10px;
        padding: 2px 7px;
        background: #FF2D55;
        color: white;
        border-radius: 10px;
        font-weight: 600;
        flex-shrink: 0;
    }}

    .publish-btn {{
        font-size: 10px;
        padding: 2px 8px;
        background: var(--accent);
        color: white;
        border: none;
        border-radius: 10px;
        cursor: pointer;
        opacity: 0;
        transition: opacity var(--transition);
        flex-shrink: 0;
        white-space: nowrap;
    }}
    .item:hover .publish-btn {{ opacity: 1; }}
    .publish-btn:hover {{ filter: brightness(1.15); }}

    /* ---- No results ---- */
    .no-results {{
        text-align: center;
        padding: 40px;
        color: var(--text-muted);
        grid-column: 1 / -1;
        font-size: 16px;
    }}

    /* ---- Error section ---- */
    .error-section {{
        background: #FFF3F3;
        border: 1px solid #FFD0D0;
        border-radius: 12px;
        padding: 20px;
        margin-top: 24px;
    }}
    .dark .error-section {{
        background: #2D1B1B;
        border-color: #5C2A2A;
    }}
    .error-section h3 {{ color: #D32F2F; margin-bottom: 8px; font-size: 14px; }}
    .error-section ul {{ padding-left: 20px; }}
    .error-item {{ color: #B71C1C; font-size: 13px; margin-bottom: 4px; }}
    .dark .error-item {{ color: #EF9A9A; }}

    /* ---- Publish modal ---- */
    .modal-overlay {{
        display: none;
        position: fixed;
        inset: 0;
        background: rgba(0,0,0,0.5);
        z-index: 1000;
        justify-content: center;
        align-items: center;
        backdrop-filter: blur(4px);
    }}
    .modal-overlay.show {{ display: flex; }}
    .modal {{
        background: var(--card-bg);
        border-radius: 20px;
        padding: 32px;
        max-width: 440px;
        width: 90%;
        box-shadow: var(--shadow-lg);
        text-align: center;
    }}
    .modal h3 {{ font-size: 20px; margin-bottom: 8px; }}
    .modal .topic-preview {{
        background: var(--filter-bg);
        border-radius: 12px;
        padding: 14px;
        margin: 16px 0;
        font-size: 14px;
        color: var(--text-secondary);
        word-break: break-all;
    }}
    .modal-actions {{
        display: flex;
        gap: 10px;
        flex-wrap: wrap;
        justify-content: center;
        margin-top: 20px;
    }}
    .modal-btn {{
        padding: 10px 24px;
        border-radius: 24px;
        border: none;
        font-size: 14px;
        font-weight: 600;
        cursor: pointer;
        transition: all var(--transition);
        color: white;
    }}
    .modal-btn:hover {{ filter: brightness(1.1); transform: scale(1.03); }}
    .modal-btn.cancel {{
        background: var(--filter-bg);
        color: var(--text-primary);
    }}

    /* ---- Responsive ---- */
    @media (max-width: 768px) {{
        body {{ padding: 12px; }}
        .grid {{ grid-template-columns: 1fr; }}
        .controls {{ flex-direction: column; align-items: stretch; }}
        .search-box {{ max-width: none; }}
        h1 {{ font-size: 26px; }}
    }}

    /* ---- Publish copy toast ---- */
    .toast {{
        position: fixed;
        bottom: 24px;
        left: 50%;
        transform: translateX(-50%);
        background: var(--card-bg);
        color: var(--text-primary);
        padding: 12px 24px;
        border-radius: 24px;
        box-shadow: var(--shadow-lg);
        font-size: 14px;
        z-index: 2000;
        opacity: 0;
        transition: opacity 0.3s;
        pointer-events: none;
    }}
    .toast.show {{ opacity: 1; }}
</style>
</head>
<body>
<div class="container">
    <header>
        <h1>🔥 多平台热点汇总</h1>
        <p class="subtitle">
            更新时间: {data["timestamp"]}
            | {data.get("total_items", sum(len(v) for v in data["results"].values()))} 条
            | {len(platforms)} 个平台
        </p>
        <div class="controls">
            <div class="search-box">
                <span class="search-icon">🔍</span>
                <input type="text" id="searchInput" placeholder="搜索热点关键词..." autocomplete="off">
            </div>
            <button class="btn active" data-platform="all" onclick="filterPlatform('all', this)">全部</button>
            {''.join(f'<button class="btn" data-platform="{p}" onclick="filterPlatform(\'{p}\', this)">{v[0]}</button>' for p, v in PLATFORM_CONFIG.items() if p in platforms)}
            <button class="btn btn-theme" onclick="toggleTheme()" title="切换深色模式">🌙</button>
        </div>
    </header>

    <div class="stats-bar">
        {''.join(f'<div class="stat"><div class="stat-value" style="color: {v[1]}">{len(data["results"].get(p, []))}</div><div class="stat-label">{v[0]}</div></div>' for p, v in PLATFORM_CONFIG.items() if p in platforms)}
    </div>

    <div class="grid" id="hotspotGrid">
        {platforms_html}
    </div>

    <div class="no-results" id="noResults" style="display:none">
        😕 没有找到匹配的热点，换个关键词试试？
    </div>

    {error_section}
</div>

<!-- Publish Modal -->
<div class="modal-overlay" id="publishModal">
    <div class="modal">
        <h3>📤 选题发布</h3>
        <p style="color: var(--text-secondary); font-size: 14px;">基于此热点创建视频并发布到多平台</p>
        <div class="topic-preview" id="modalTopic"></div>
        <p style="font-size: 13px; color: var(--text-secondary); margin-top: 12px;">
            将从 <strong>douyin-agent</strong> skill 发起全平台发布流程。<br>
            可发布平台：抖音 · 快手 · 微信视频号
        </p>
        <div class="modal-actions">
            <button class="modal-btn cancel" onclick="closeModal()">取消</button>
            <button class="modal-btn" style="background: #111" onclick="copyTopic()">📋 复制选题</button>
            <button class="modal-btn" style="background: #FF2D55" onclick="publishTopic()">🚀 一键发布</button>
        </div>
    </div>
</div>

<div class="toast" id="toast"></div>

<script>
    const allResults = {results_json};
    const platformColors = {platform_colors};
    const platformNames = {platform_names_json};
    let currentPlatform = 'all';
    let isDark = false;

    // ---- Search ----
    document.getElementById('searchInput').addEventListener('input', function(e) {{
        const query = e.target.value.toLowerCase().trim();
        let visibleCount = 0;

        document.querySelectorAll('.item').forEach(item => {{
            const title = item.querySelector('.title').textContent.toLowerCase();
            const matches = !query || title.includes(query);
            const platformOk = currentPlatform === 'all' || item.dataset.platform === currentPlatform;

            if (matches && platformOk) {{
                item.classList.remove('hidden-by-search', 'hidden-by-platform');
                visibleCount++;
            }} else if (!matches) {{
                item.classList.add('hidden-by-search');
            }}
        }});

        // Show/hide platform cards
        document.querySelectorAll('.platform-card').forEach(card => {{
            const visibleItems = card.querySelectorAll('.item:not(.hidden-by-search):not(.hidden-by-platform)');
            if (visibleItems.length === 0 && query) {{
                card.classList.add('hidden');
            }} else {{
                card.classList.remove('hidden');
            }}
        }});

        document.getElementById('noResults').style.display = visibleCount === 0 ? 'block' : 'none';
    }});

    // ---- Platform filter ----
    function filterPlatform(platform, btn) {{
        currentPlatform = platform;
        document.querySelectorAll('[data-platform]').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');

        const query = document.getElementById('searchInput').value.toLowerCase().trim();
        let visibleCount = 0;

        document.querySelectorAll('.item').forEach(item => {{
            const title = item.querySelector('.title').textContent.toLowerCase();
            const matches = !query || title.includes(query);
            const platformOk = platform === 'all' || item.dataset.platform === platform;

            if (matches && platformOk) {{
                item.classList.remove('hidden-by-search', 'hidden-by-platform');
                visibleCount++;
            }} else if (!platformOk) {{
                item.classList.add('hidden-by-platform');
            }}
        }});

        document.querySelectorAll('.platform-card').forEach(card => {{
            if (platform === 'all') {{
                card.classList.remove('hidden');
            }} else {{
                const cardPlatform = card.querySelector('.item')?.dataset.platform;
                card.classList.toggle('hidden', cardPlatform !== platform);
            }}
        }});

        document.getElementById('noResults').style.display = visibleCount === 0 ? 'block' : 'none';
    }}

    // ---- Dark mode ----
    function toggleTheme() {{
        isDark = !isDark;
        document.documentElement.classList.toggle('dark', isDark);
        const btn = document.querySelector('.btn-theme');
        btn.textContent = isDark ? '☀️' : '🌙';
        localStorage.setItem('hotspot-theme', isDark ? 'dark' : 'light');
    }}

    // Load saved theme
    if (localStorage.getItem('hotspot-theme') === 'dark') {{
        isDark = true;
        document.documentElement.classList.add('dark');
        document.querySelector('.btn-theme').textContent = '☀️';
    }}

    // ---- Publish flow ----
    let currentPublishTopic = '';

    function openPublishModal(title) {{
        currentPublishTopic = title;
        document.getElementById('modalTopic').textContent = title;
        document.getElementById('publishModal').classList.add('show');
    }}

    function closeModal() {{
        document.getElementById('publishModal').classList.remove('show');
    }}

    document.getElementById('publishModal').addEventListener('click', function(e) {{
        if (e.target === this) closeModal();
    }});

    function copyTopic() {{
        navigator.clipboard.writeText(currentPublishTopic).then(() => {{
            showToast('✅ 选题已复制！在 douyin-agent 中粘贴即可发布');
        }});
        closeModal();
    }}

    function publishTopic() {{
        // Build command text for douyin-agent
        const cmd = `用 douyin-agent 发布一个关于"${{currentPublishTopic}}"的视频，视频文件路径待指定，标题和描述围绕这个话题`;
        navigator.clipboard.writeText(cmd).then(() => {{
            showToast('✅ 发布指令已复制！粘贴到 WorkBuddy 对话中即可启动全平台发布');
        }});
        closeModal();
    }}

    function showToast(msg) {{
        const toast = document.getElementById('toast');
        toast.textContent = msg;
        toast.classList.add('show');
        setTimeout(() => toast.classList.remove('show'), 3000);
    }}

    // ---- ESC to close modal ----
    document.addEventListener('keydown', function(e) {{
        if (e.key === 'Escape') closeModal();
    }});
</script>
</body>
</html>'''

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def _build_platform_cards(data: dict) -> str:
    """Build HTML for all platform cards."""
    cards = []
    for platform in data.get("sources", []):
        items = data["results"].get(platform, [])
        if not items:
            continue
        name, color, emoji = PLATFORM_CONFIG.get(platform, (platform, "#666", ""))
        items_html = _build_items(items, platform, color)
        cards.append(
            f'<div class="platform-card" data-platform="{platform}">'
            f'<div class="card-header">'
            f'<h2 style="color: {color};">{name}</h2>'
            f'<span class="card-count">{len(items)} 条</span>'
            f'</div>'
            f'<div class="hotspot-list">{items_html}</div>'
            f'</div>'
        )
    return "\n".join(cards) if cards else '<div class="no-results">暂无数据</div>'


def _build_items(items: list, platform: str, color: str) -> str:
    """Build HTML for rank items."""
    html_parts = []
    # Calculate max heat for bar scaling
    heat_values = [
        item.get("heat", 0) for item in items if item.get("heat") is not None
    ]
    max_heat = max(heat_values) if heat_values else 100

    for item in items:
        rank = item.get("rank", 0)
        title = item.get("title", "")
        heat = item.get("heat")
        heat_raw = item.get("heat_raw", "")
        is_hot = item.get("is_hot", False)
        url = item.get("url", "")

        # Rank class
        rank_class = ""
        if rank == 1:
            rank_class = "top1"
        elif rank == 2:
            rank_class = "top2"
        elif rank == 3:
            rank_class = "top3"

        # Hot badge
        hot_badge = '<span class="hot-badge">热</span>' if is_hot else ""

        # Heat bar
        heat_bar = ""
        heat_display = ""
        if heat is not None:
            pct = min(100, int((heat / max_heat) * 100)) if max_heat > 0 else 0
            heat_bar = (
                f'<div class="heat-bar-container">'
                f'<div class="heat-bar" style="width:{pct}%;background:{color};"></div>'
                f'</div>'
            )
            heat_display = f'<span class="heat-value">{heat:.1f}万</span>'
        elif heat_raw:
            heat_display = f'<span class="heat-value" style="font-size:10px">{heat_raw[:8]}</span>'
            heat_bar = '<div class="heat-bar-container"></div>'

        # Publish button
        escaped_title = title.replace("'", "\\'").replace('"', "&quot;")
        publish_btn = (
            f'<button class="publish-btn" onclick="event.stopPropagation();'
            f"openPublishModal('{escaped_title}')\">发布</button>"
        )

        html_parts.append(
            f'<div class="item" data-platform="{platform}" data-title="{escaped_title}">'
            f'<span class="rank {rank_class}">{rank}</span>'
            f'<span class="title">{title}</span>'
            f'{hot_badge}'
            f'{heat_bar}'
            f'{heat_display}'
            f'{publish_btn}'
            f'</div>'
        )
    return "\n".join(html_parts)


def main():
    """CLI entry point for pyproject.toml [project.scripts]."""
    import argparse
    parser = argparse.ArgumentParser(description="Generate HTML hotspot report")
    parser.add_argument("input", help="Input JSON file from hotspot-fetch")
    parser.add_argument("output", help="Output HTML file path")
    args = parser.parse_args()
    path = generate_html_report(args.input, args.output)
    print(f"HTML report generated: {path}")


if __name__ == "__main__":
    main()
