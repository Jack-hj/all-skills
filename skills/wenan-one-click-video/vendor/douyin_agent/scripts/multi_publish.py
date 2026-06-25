"""
多平台发布调度器

功能：
- 按顺序依次发布到多个平台（抖音、快手、视频号）
- 可通过配置启用/禁用指定平台
- 汇总各平台发布结果
- 任一平台失败不影响其他平台继续发布（stop_on_first_failure 模式除外）

支持平台：
  - douyin   → creator.douyin.com      (scripts/upload.py)
  - kuaishou → cp.kuaishou.com         (scripts/kuaishou_upload.py)
  - channels → channels.weixin.qq.com  (scripts/channels_upload.py)
"""

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILL_ROOT = Path(__file__).parent.parent

from .utils import log


# ============================================================
# 平台注册表（新增平台在这里添加）
# ============================================================

PLATFORM_REGISTRY = {
    "douyin": {
        "name": "抖音",
        "module": "scripts.upload",
        "func": "upload_video",
        "auth_module": "scripts.auth",
        "auth_check": "check_session_valid",
    },
    "kuaishou": {
        "name": "快手",
        "module": "scripts.kuaishou_upload",
        "func": "upload_video",
        "auth_module": "scripts.kuaishou_auth",
        "auth_check": "check_session_valid",
    },
    "channels": {
        "name": "微信视频号",
        "module": "scripts.channels_upload",
        "func": "upload_video",
        "auth_module": "scripts.channels_auth",
        "auth_check": "check_session_valid",
    },
}

# 默认发布顺序
DEFAULT_PUBLISH_ORDER = ["douyin", "kuaishou", "channels"]


# ============================================================
# 1. 多平台发布主函数
# ============================================================

async def publish_to_platforms(
    video_path: str,
    title: str,
    config: dict = None,
    tags: list = None,
    cover_path: str = None,
    schedule_time: str = None,
    account_id: str = "default",
    platforms: list = None,
) -> dict:
    """
    顺序发布到多个平台

    Args:
        video_path: 视频文件路径
        title: 视频标题/文案
        config: 全局配置字典
        tags: 话题标签
        cover_path: 封面图片路径
        schedule_time: 定时发布时间 ISO 8601
        account_id: 账号标识（所有平台共用同一 account_id）
        platforms: 指定要发布的平台列表，如 ["douyin", "kuaishou"]
                   若为 None，则按 config.platforms 中 enabled=true 的平台发布

    Returns:
        {
            "success": bool,          # 是否所有平台都成功
            "partial_success": bool,  # 是否有至少一个平台成功
            "results": {
                "douyin":   {...},    # 各平台结果
                "kuaishou": {...},
                "channels": {...},
            },
            "summary": "...",         # 人类可读摘要
        }
    """
    cfg = config or {}
    multi_cfg = cfg.get("multi_publish", {})
    stop_on_first_failure = multi_cfg.get("stop_on_first_failure", False)

    # 确定要发布的平台列表
    target_platforms = _resolve_target_platforms(platforms, cfg)

    if not target_platforms:
        return {
            "success": False,
            "partial_success": False,
            "results": {},
            "summary": "没有启用任何平台。请在配置中启用至少一个平台，或传入 platforms 参数。",
        }

    log.info(f"=== 多平台发布开始 ===")
    log.info(f"目标平台: {[PLATFORM_REGISTRY[p]['name'] for p in target_platforms if p in PLATFORM_REGISTRY]}")
    log.info(f"视频: {video_path}")
    log.info(f"标题: {title[:50]}...")

    results = {}
    all_success = True
    any_success = False
    start_time = datetime.now(timezone.utc)

    for platform in target_platforms:
        if platform not in PLATFORM_REGISTRY:
            log.warning(f"未知平台: {platform}，跳过")
            results[platform] = {
                "success": False,
                "error_code": "UNKNOWN_PLATFORM",
                "message": f"未知平台: {platform}",
            }
            all_success = False
            continue

        platform_info = PLATFORM_REGISTRY[platform]
        platform_name = platform_info["name"]

        log.info(f"\n{'='*40}")
        log.info(f"开始发布到 {platform_name}...")
        log.info(f"{'='*40}")

        try:
            # 动态导入对应平台的 upload 模块
            import importlib
            upload_module = importlib.import_module(platform_info["module"])
            upload_func = getattr(upload_module, platform_info["func"])

            platform_result = await upload_func(
                video_path=video_path,
                title=title,
                config=cfg,
                tags=tags,
                cover_path=cover_path,
                schedule_time=schedule_time,
                account_id=account_id,
            )

            # 确保 platform 字段已标记
            if "platform" not in platform_result:
                platform_result["platform"] = platform

            results[platform] = platform_result

            if platform_result.get("success"):
                any_success = True
                log.info(f"✅ {platform_name} 发布成功！")
            else:
                all_success = False
                log.warning(f"❌ {platform_name} 发布失败: {platform_result.get('message', '未知错误')}")
                if stop_on_first_failure:
                    log.warning("stop_on_first_failure=True，中止后续平台发布")
                    break

            # 平台之间添加延迟，避免行为异常
            if platform != target_platforms[-1]:
                await asyncio.sleep(3)

        except Exception as e:
            log.error(f"{platform_name} 发布异常: {e}")
            results[platform] = {
                "success": False,
                "platform": platform,
                "error_code": "PLATFORM_ERROR",
                "message": f"{platform_name} 发布异常: {e}",
            }
            all_success = False
            if stop_on_first_failure:
                break

    # 生成汇总报告
    summary = _generate_summary(results, start_time)

    return {
        "success": all_success,
        "partial_success": any_success,
        "results": results,
        "summary": summary,
        "published_count": sum(1 for r in results.values() if r.get("success")),
        "total_count": len(results),
    }


def _resolve_target_platforms(platforms: list, config: dict) -> list:
    """
    确定要发布的平台列表

    优先级：
    1. 显式传入的 platforms 参数
    2. config.platforms 中 enabled=true 的平台
    3. 默认只使用抖音（向下兼容）
    """
    if platforms:
        # 过滤掉不存在的平台
        valid = [p for p in platforms if p in PLATFORM_REGISTRY]
        if len(valid) != len(platforms):
            invalid = set(platforms) - set(PLATFORM_REGISTRY.keys())
            log.warning(f"以下平台不存在，已忽略: {invalid}")
        return valid

    platforms_cfg = config.get("platforms", {})
    if platforms_cfg:
        enabled = [
            p for p in DEFAULT_PUBLISH_ORDER
            if platforms_cfg.get(p, {}).get("enabled", False)
        ]
        return enabled

    # 向下兼容：默认只发抖音
    return ["douyin"]


def _generate_summary(results: dict, start_time: datetime) -> str:
    """生成人类可读的发布汇总"""
    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
    lines = [f"多平台发布完成（耗时 {elapsed:.0f}s）："]

    for platform, result in results.items():
        platform_name = PLATFORM_REGISTRY.get(platform, {}).get("name", platform)
        if result.get("success"):
            video_id = result.get("video_id", "")
            url = result.get("url", "")
            extra = f" | ID: {video_id}" if video_id else ""
            extra += f" | 链接: {url}" if url else ""
            lines.append(f"  ✅ {platform_name}: 发布成功{extra}")
        else:
            err_msg = result.get("message", "未知错误")[:80]
            lines.append(f"  ❌ {platform_name}: 失败 — {err_msg}")

    return "\n".join(lines)


# ============================================================
# 2. 多平台登录状态检查
# ============================================================

def check_all_sessions(account_id: str = "default", platforms: list = None) -> dict:
    """
    检查多个平台的登录状态

    Returns:
        {
            "douyin":   {"logged_in": True, "message": "..."},
            "kuaishou": {"logged_in": False, "message": "..."},
            "channels": {"logged_in": False, "message": "..."},
        }
    """
    import importlib
    target = platforms or list(PLATFORM_REGISTRY.keys())
    results = {}

    for platform in target:
        if platform not in PLATFORM_REGISTRY:
            continue
        info = PLATFORM_REGISTRY[platform]
        platform_name = info["name"]
        try:
            auth_module = importlib.import_module(info["auth_module"])
            check_func = getattr(auth_module, info["auth_check"])
            is_valid = check_func(account_id)
            results[platform] = {
                "logged_in": is_valid,
                "platform_name": platform_name,
                "message": f"{'已登录' if is_valid else '未登录'}",
            }
        except Exception as e:
            results[platform] = {
                "logged_in": False,
                "platform_name": platform_name,
                "message": f"检查失败: {e}",
            }

    return results


# ============================================================
# CLI 入口
# ============================================================

async def main_async():
    import argparse

    parser = argparse.ArgumentParser(description="多平台视频发布调度器")
    sub = parser.add_subparsers(dest="action")

    # 发布子命令
    p_pub = sub.add_parser("publish", help="发布视频到多个平台")
    p_pub.add_argument("--video", required=True, help="视频文件路径")
    p_pub.add_argument("--title", required=True, help="视频标题/文案")
    p_pub.add_argument("--tags", nargs="*", default=[], help="话题标签")
    p_pub.add_argument("--cover", default=None, help="封面图片路径")
    p_pub.add_argument("--schedule", default=None, help="定时发布时间 ISO 8601")
    p_pub.add_argument("--account", default="default", help="账号标识")
    p_pub.add_argument(
        "--platforms", nargs="*",
        choices=list(PLATFORM_REGISTRY.keys()),
        help="指定平台（默认读取配置）"
    )

    # 状态检查
    p_status = sub.add_parser("status", help="检查各平台登录状态")
    p_status.add_argument("--account", default="default")
    p_status.add_argument("--platforms", nargs="*")

    args = parser.parse_args()

    if args.action == "publish":
        result = await publish_to_platforms(
            video_path=args.video,
            title=args.title,
            tags=args.tags,
            cover_path=args.cover,
            schedule_time=args.schedule,
            account_id=args.account,
            platforms=args.platforms,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("\n" + result.get("summary", ""))

    elif args.action == "status":
        results = check_all_sessions(
            account_id=args.account,
            platforms=args.platforms,
        )
        print("\n各平台登录状态:")
        for platform, info in results.items():
            icon = "✅" if info["logged_in"] else "❌"
            print(f"  {icon} {info['platform_name']}: {info['message']}")
    else:
        parser.print_help()


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
