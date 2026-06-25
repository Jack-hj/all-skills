"""
multi-platform-hotspot — 多平台热点聚合工具（通用便携版）

Usage:
    from multi_platform_hotspot import fetch_hotspots, generate_html_report
    
    # 获取所有平台热点
    result = await fetch_hotspots.main()
    
    # 生成 HTML 报告
    generate_report.generate_html_report("hotspots.json", "report.html")
"""

from .scripts.fetch_hotspots import HotspotFetcher, main as fetch_main
from .scripts.generate_report import generate_html_report

__version__ = "2.0.0"
__all__ = ["HotspotFetcher", "fetch_main", "generate_html_report"]
