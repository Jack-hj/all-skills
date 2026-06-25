#!/usr/bin/env python3
"""
Multi-platform hotspot fetcher using tophub.today aggregation.
Uses BeautifulSoup for robust HTML parsing with fallback data sources.

Platforms: weibo, zhihu, baidu, 36kr, douyin, bilibili
Data sources (in priority order): tophub.today → hotflashnews.com
"""

import asyncio
import json
import sys
import re
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from html import unescape

try:
    from bs4 import BeautifulSoup
except ImportError:
    print("beautifulsoup4 is required. Install: pip install beautifulsoup4 lxml")
    sys.exit(1)

try:
    import httpx
except ImportError:
    print("httpx is required. Install: pip install httpx")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Platform definitions
# ---------------------------------------------------------------------------

PLATFORM_CONFIG = {
    "weibo": {
        "name": "微博热搜",
        "color": "#E6162D",
        "tophub_id": "KqndgxeLl9",
        "tophub_domain": "s.weibo.com",
        "hotflashnews_key": "weibo",
        "heat_pattern": r"(\d+\.?\d*)\s*万",
    },
    "zhihu": {
        "name": "知乎热榜",
        "color": "#0066FF",
        "tophub_id": "mproPpoq6O",
        "tophub_domain": "zhihu.com",
        "hotflashnews_key": "zhihu",
        "heat_pattern": r"(\d+\.?\d*)\s*万\s*热度",
    },
    "baidu": {
        "name": "百度热搜",
        "color": "#2932E1",
        "tophub_id": "Jb0vmloB1G",
        "tophub_domain": "baidu.com",
        "hotflashnews_key": "baidu",
        "heat_pattern": r"(\d+\.?\d*)\s*万",
    },
    "36kr": {
        "name": "36氪热榜",
        "color": "#F57A25",
        "tophub_id": "Q1Vd5Ko85R",
        "tophub_domain": "36kr.com",
        "hotflashnews_key": "36kr",
        "heat_pattern": None,
    },
    "douyin": {
        "name": "抖音热搜",
        "color": "#000000",
        "tophub_id": "DpQvNABoNE",
        "tophub_domain": "douyin.com",
        "hotflashnews_key": "douyin",
        "heat_pattern": r"(\d+\.?\d*)\s*万",
    },
    "bilibili": {
        "name": "B站热门",
        "color": "#FB7299",
        "tophub_id": "74KvxwokxM",
        "tophub_domain": "bilibili.com",
        "hotflashnews_key": "bilibili",
        "heat_pattern": r"(\d+\.?\d*)\s*万",
    },
}

# Platforms to fetch, in display order
PLATFORM_ORDER = ["weibo", "zhihu", "baidu", "36kr", "douyin", "bilibili"]


class HotspotItem:
    """A single hotspot item."""

    def __init__(
        self,
        title: str,
        rank: int,
        platform: str,
        heat: Optional[float] = None,
        heat_raw: Optional[str] = None,
        url: Optional[str] = None,
        is_hot: bool = False,
    ):
        self.title = title
        self.rank = rank
        self.platform = platform
        self.heat = heat
        self.heat_raw = heat_raw
        self.url = url
        self.is_hot = is_hot

    def to_dict(self) -> Dict:
        d = {
            "title": self.title,
            "rank": self.rank,
            "is_hot": self.is_hot,
            "platform": self.platform,
        }
        if self.heat is not None:
            d["heat"] = self.heat
        if self.heat_raw:
            d["heat_raw"] = self.heat_raw
        if self.url:
            d["url"] = self.url
        return d


class HotspotFetcher:
    """Multi-platform hotspot fetcher with fallback sources."""

    def __init__(self, max_items_per_platform: int = 50):
        self.results: Dict[str, List[Dict]] = {}
        self.errors: Dict[str, str] = {}
        self.max_items = max_items_per_platform

    # ------------------------------------------------------------------
    # Tophub.today source
    # ------------------------------------------------------------------

    async def _fetch_tophub_platform(
        self, client: httpx.AsyncClient, platform_key: str
    ) -> Optional[List[Dict]]:
        """Fetch a single platform's data from tophub.today."""
        cfg = PLATFORM_CONFIG[platform_key]
        tophub_id = cfg["tophub_id"]
        url = f"https://tophub.today/n/{tophub_id}"

        for attempt in range(3):
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                resp.encoding = "utf-8"
                return self._parse_tophub_html(resp.text, platform_key)
            except Exception as e:
                if attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                else:
                    self.errors[f"tophub:{platform_key}"] = str(e)
        return None

    def _parse_tophub_html(self, html: str, platform_key: str) -> List[Dict]:
        """Parse tophub.today HTML with BeautifulSoup.

        Handles both:
        - Homepage format: <div class="cc-cd-cb-ll"> with <span class="s h">, <span class="t">, <span class="e">
        - Per-platform page format: <table> with <td> elements
        """
        soup = BeautifulSoup(html, "lxml")
        items = []

        # Try per-platform table format first (used on /n/{id} pages)
        table_items = self._parse_tophub_table(soup, platform_key)
        if len(table_items) >= 3:
            return table_items

        # Fallback to homepage format (used on / page)
        return self._parse_tophub_homepage(soup, platform_key)

    def _parse_tophub_table(self, soup: BeautifulSoup, platform_key: str) -> List[Dict]:
        """Parse tophub per-platform table format.

        Handles multiple table layouts by using the <a itemid> tags as anchors,
        then walking up to the parent <tr> to extract rank and heat context.

        Common layouts:
        - weibo: rank td | title+link td | heat td
        - zhihu: rank td | img td | title td + heat div | detail td
        - baidu: similar to weibo
        - 36kr: rank td | title td (no heat)
        """
        items = []
        seen_titles = set()

        for tr in soup.find_all("tr"):
            cells = tr.find_all("td")
            if len(cells) < 2:
                continue

            # Extract rank from first cell
            rank_text = cells[0].get_text(strip=True).rstrip(".")
            try:
                rank = int(rank_text)
            except (ValueError, TypeError):
                continue

            # Find the <a> tag with itemid (title anchor) anywhere in this row
            a_tag = tr.find("a", attrs={"itemid": True})
            if not a_tag:
                # Fallback: find any <a> with href to the original platform
                for td in cells[1:]:
                    a_tag = td.find("a", href=re.compile(r"(zhihu\.com|s\.weibo\.com|baidu\.com|36kr\.com|douyin\.com|bilibili\.com)"))
                    if a_tag:
                        break
            if not a_tag:
                continue

            title = unescape(a_tag.get_text(strip=True))
            url = a_tag.get("href", "")

            if not title or len(title) < 2 or title in seen_titles:
                continue
            seen_titles.add(title)

            # Extract heat: try dedicated heat cell, then fallback to row text
            heat_raw = None
            heat_val = None

            # Method 1: Look for a td with heat-like class or content
            for td in cells:
                td_text = td.get_text(strip=True)
                # Skip if this is the rank or title cell
                if td_text in (str(rank), str(rank) + "."):
                    continue
                if title and td_text.startswith(title[:10]):
                    continue
                # Check if it looks like a heat value
                if re.search(r"(\d+\.?\d*)\s*万", td_text):
                    heat_raw = td_text
                    break

            # Method 2: If no dedicated heat cell, look for heat patterns in row's full text
            if not heat_raw:
                all_text = tr.get_text(" ", strip=True)
                m = re.search(r"(\d+\.?\d*\s*万\s*(?:热度)?)$", all_text)
                if m:
                    heat_raw = m.group(1)

            # Method 3: Extract heat from desc divs (zhihu format)
            if not heat_raw:
                desc_div = tr.find("div", class_=re.compile("desc"))
                if desc_div:
                    desc_text = desc_div.get_text(strip=True)
                    if re.search(r"万", desc_text):
                        heat_raw = desc_text

            if heat_raw:
                heat_val = self._parse_heat(heat_raw, platform_key)

            items.append(
                HotspotItem(
                    title=title,
                    rank=rank,
                    platform=platform_key,
                    heat=heat_val,
                    heat_raw=heat_raw,
                    url=url,
                    is_hot=(rank <= 3),
                ).to_dict()
            )

            if len(items) >= self.max_items:
                break

        return items

    def _parse_tophub_homepage(self, soup: BeautifulSoup, platform_key: str) -> List[Dict]:
        """Parse tophub homepage format (div-based structure).

        Structure:
        <a itemid="...">
            <div class="cc-cd-cb-ll">
                <span class="s h">N</span>
                <span class="t">Title</span>
                <span class="e">Extra</span>
            </div>
        </a>
        """
        items = []
        seen_titles = set()

        for a_tag in soup.find_all("a", attrs={"itemid": True}):
            container = a_tag.find("div", class_="cc-cd-cb-ll")
            if not container:
                continue

            rank_span = container.find("span", class_="s")
            if not rank_span:
                continue
            try:
                rank = int(rank_span.get_text(strip=True))
            except ValueError:
                continue

            title_span = container.find("span", class_="t")
            if not title_span:
                continue
            title = unescape(title_span.get_text(strip=True))

            if not title or len(title) < 2 or title in seen_titles:
                continue
            seen_titles.add(title)

            extra_span = container.find("span", class_="e")
            heat_raw = None
            heat_val = None
            if extra_span:
                heat_raw = extra_span.get_text(strip=True)
                heat_val = self._parse_heat(heat_raw, platform_key)

            url = a_tag.get("href", "")
            if url and url.startswith("/"):
                url = f"https://tophub.today{url}"

            items.append(
                HotspotItem(
                    title=title,
                    rank=rank,
                    platform=platform_key,
                    heat=heat_val,
                    heat_raw=heat_raw,
                    url=url,
                    is_hot=(rank <= 3),
                ).to_dict()
            )

            if len(items) >= self.max_items:
                break

        return items

    # ------------------------------------------------------------------
    # hotflashnews.com source (fallback)
    # ------------------------------------------------------------------

    async def _fetch_hotflashnews_platform(
        self, client: httpx.AsyncClient, platform_key: str
    ) -> Optional[List[Dict]]:
        """Fetch from hotflashnews.com as fallback."""
        cfg = PLATFORM_CONFIG[platform_key]
        hfn_key = cfg.get("hotflashnews_key")
        if not hfn_key:
            return None

        url = f"https://hotflashnews.com/platform/{hfn_key}"

        for attempt in range(2):
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                resp.encoding = "utf-8"
                return self._parse_hotflashnews_html(resp.text, platform_key)
            except Exception as e:
                if attempt < 1:
                    await asyncio.sleep(2)
                else:
                    self.errors[f"hotflashnews:{platform_key}"] = str(e)
        return None

    def _parse_hotflashnews_html(self, html: str, platform_key: str) -> List[Dict]:
        """Parse hotflashnews.com HTML.

        hotflashnews is a JS SPA, but links are in the HTML source.
        Extract <a> tags with platform-specific hrefs to get title+url.
        """
        items = []
        seen_titles = set()
        soup = BeautifulSoup(html, "lxml")

        rank = 0
        for a_tag in soup.find_all("a", href=True):
            title = unescape(a_tag.get_text(strip=True))
            href = a_tag["href"]

            # Skip navigation links, keep only content links
            if not title or len(title) < 2:
                continue
            if href.startswith("/") or href.startswith("#"):
                continue
            if title in seen_titles:
                continue

            # Check if this looks like a news/search link to the target platform
            cfg = PLATFORM_CONFIG[platform_key]
            domain = cfg.get("tophub_domain", "")
            if domain and domain not in href and "hotflashnews" not in href:
                # Not a platform link, skip unless it's a meaningful title
                if len(title) < 6:
                    continue

            seen_titles.add(title)
            rank += 1

            items.append(
                HotspotItem(
                    title=title,
                    rank=rank,
                    platform=platform_key,
                    url=href if not href.startswith("/") else f"https://hotflashnews.com{href}",
                    is_hot=(rank <= 3),
                ).to_dict()
            )

            if len(items) >= self.max_items:
                break

        return items

    # ------------------------------------------------------------------
    # Heat value parsing
    # ------------------------------------------------------------------

    def _parse_heat(self, raw: str, platform_key: str) -> Optional[float]:
        """Parse heat value from raw text like '118万', '276 万热度', etc."""
        if not raw:
            return None

        cfg = PLATFORM_CONFIG[platform_key]
        pattern = cfg.get("heat_pattern")
        if pattern:
            m = re.search(pattern, raw)
            if m:
                try:
                    return float(m.group(1))
                except (ValueError, IndexError):
                    pass

        # Generic fallback: extract first number before "万" or raw number
        m = re.search(r"(\d+\.?\d*)\s*万", raw)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass

        m = re.search(r"(\d+\.?\d*)", raw)
        if m:
            try:
                val = float(m.group(1))
                return val if val < 10000 else val / 10000
            except ValueError:
                pass

        return None

    # ------------------------------------------------------------------
    # Main fetch orchestration
    # ------------------------------------------------------------------

    async def fetch_platform(
        self, client: httpx.AsyncClient, platform_key: str
    ) -> Optional[List[Dict]]:
        """Fetch a platform with fallback chain: tophub → hotflashnews."""
        # Try tophub first
        items = await self._fetch_tophub_platform(client, platform_key)
        if items and len(items) >= 3:
            return items

        # Fallback to hotflashnews
        items = await self._fetch_hotflashnews_platform(client, platform_key)
        if items:
            return items

        return None

    async def run(self, platforms: Optional[List[str]] = None) -> str:
        """Fetch all platforms and return JSON."""
        if platforms is None:
            platforms = PLATFORM_ORDER

        # Consolidate errors across sources
        all_errors: Dict[str, str] = {}

        async with httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
        ) as client:
            # Fetch all platforms concurrently
            tasks = {
                platform_key: self.fetch_platform(client, platform_key)
                for platform_key in platforms
            }
            gathered = await asyncio.gather(*tasks.values(), return_exceptions=True)

            for platform_key, result in zip(tasks.keys(), gathered):
                if isinstance(result, Exception):
                    all_errors[platform_key] = str(result)
                    self.results[platform_key] = []
                elif result is None or len(result) == 0:
                    all_errors[platform_key] = self.errors.get(
                        f"tophub:{platform_key}",
                        self.errors.get(
                            f"hotflashnews:{platform_key}", "所有数据源均失败"
                        ),
                    )
                    self.results[platform_key] = []
                else:
                    self.results[platform_key] = result

        # Build output
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        sources = [k for k in platforms if self.results.get(k)]
        total_items = sum(len(v) for v in self.results.values())

        return json.dumps(
            {
                "timestamp": timestamp,
                "total_items": total_items,
                "sources": sources,
                "results": self.results,
                "errors": all_errors if all_errors else None,
                "platform_names": {
                    k: v["name"] for k, v in PLATFORM_CONFIG.items() if k in platforms
                },
            },
            ensure_ascii=False,
            indent=2,
        )

    # ------------------------------------------------------------------
    # Text output
    # ------------------------------------------------------------------

    @staticmethod
    def format_text(json_str: str) -> str:
        """Format JSON output as readable text summary."""
        data = json.loads(json_str)
        lines = []
        lines.append(f"🔥 多平台热点汇总 ({data['timestamp']})")
        lines.append(f"共 {data['total_items']} 条，{len(data['sources'])} 个平台\n")
        lines.append("=" * 60)

        for platform in data["sources"]:
            items = data["results"].get(platform, [])
            name = data.get("platform_names", {}).get(platform, platform)
            lines.append(f"\n## {name} ({len(items)}条)")
            lines.append("-" * 40)

            for item in items[:30]:
                hot_tag = " 🔥" if item.get("is_hot") else ""
                trend_tag = ""
                if item.get("heat") is not None:
                    trend_tag = f"  [{item['heat']:.1f}万]"

                lines.append(f"  {item['rank']:>2}. {item['title']}{trend_tag}{hot_tag}")

        if data.get("errors"):
            lines.append("\n\n⚠️ 部分平台获取失败:")
            for platform, error in data["errors"].items():
                lines.append(f"  - {platform}: {str(error)[:100]}")

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

async def main():
    import argparse

    parser = argparse.ArgumentParser(description="Multi-platform hotspot fetcher")
    parser.add_argument("--format", choices=["json", "text"], default="text", help="Output format")
    parser.add_argument("--output", help="Output file path for JSON")
    parser.add_argument(
        "--platforms",
        nargs="*",
        help="Specific platforms to fetch (default: all)",
    )
    parser.add_argument(
        "--max-items",
        type=int,
        default=50,
        help="Max items per platform (default: 50)",
    )
    args = parser.parse_args()

    fetcher = HotspotFetcher(max_items_per_platform=args.max_items)
    result = await fetcher.run(platforms=args.platforms)

    if args.output and args.format == "json":
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result)
        print(f"Results saved to {args.output}", file=sys.stderr)

    if args.format == "text":
        print(HotspotFetcher.format_text(result))
    else:
        print(result)


def main_async_wrapper():
    """Sync wrapper for pyproject.toml [project.scripts] entry point."""
    asyncio.run(main())


if __name__ == "__main__":
    asyncio.run(main())
