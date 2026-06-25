"""
配置管理模块（便携独立版）

配置和 session 存储位置（按优先级）：
1. 环境变量 DOUYIN_AGENT_HOME 指定目录
2. 默认为 ~/.douyin-agent/

功能：
- 配置文件读写（config.json）
- 默认配置模板加载（包内 default_config.json）
- 深度合并（用户覆盖默认值）
"""

import json
import os
import re
import sys
from pathlib import Path

# 用户数据目录（config.json, sessions/ 都在这）
HOME_DIR = Path(os.environ.get("DOUYIN_AGENT_HOME", Path.home() / ".douyin-agent"))
DATA_HOME = HOME_DIR  # 兼容别名
CONFIG_FILE = HOME_DIR / "config.json"

# 包内默认配置路径（随代码分发，只读）
_PKG_DIR = Path(__file__).parent
DEFAULT_CONFIG_FILE = _PKG_DIR / "default_config.json"

# session 目录
SESSIONS_DIR = HOME_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# 1. 加载 & 合并配置
# ============================================================

def load_config() -> dict:
    """加载完整配置（默认模板 + 用户自定义深度合并）"""
    defaults = _load_defaults()
    user_cfg = _load_user_config()
    if not user_cfg:
        return defaults
    merged = _deep_merge(defaults, user_cfg)
    log.debug("配置已加载")
    return merged


def _load_defaults() -> dict:
    """加载默认配置模板"""
    if DEFAULT_CONFIG_FILE.exists():
        try:
            with open(DEFAULT_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except (json.JSONDecodeError, OSError) as e:
            log.warning(f"默认配置读取失败: {e}")
    return {
        "publish_mode": "fire_and_forget",
        "data_format": "text_table",
        "error_handling": {"auto_retry": True, "retry_count": 2},
        "rate_limit": {
            "max_daily_publishes": 10,
            "min_interval_seconds": 30,
            "behavior_delay_range_ms": [1000, 3000],
        },
        "upload": {"video_max_size_mb": 500},
    }


def _load_user_config() -> dict | None:
    """加载用户个人配置"""
    if not CONFIG_FILE.exists():
        return None
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and len(data) > 0:
                return data
    except (json.JSONDecodeError, OSError) as e:
        log.warning(f"用户配置读取失败: {e}")
    return None


def save_config(config: dict) -> bool:
    """保存用户配置到 config.json"""
    try:
        HOME_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        log.info("配置已保存")
        return True
    except OSError as e:
        log.error(f"配置保存失败: {e}")
        return False


# ============================================================
# 2. 深度合并
# ============================================================

def _deep_merge(base: dict, override: dict) -> dict:
    """递归深度合并：override 覆盖 base 中同 key 的值"""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def apply_temp_override(config: dict, overrides: dict | None) -> dict:
    """应用单次临时参数覆盖（不写入文件）"""
    if not overrides:
        return config
    return _deep_merge(config.copy(), overrides)


# ============================================================
# 3. 首次引导向导
# ============================================================

def is_first_time() -> bool:
    """检查是否为首次使用（无用户配置）"""
    return not CONFIG_FILE.exists()


def run_wizard_interactive() -> dict:
    """交互式首次引导（CLI 场景）"""
    print("\n" + "=" * 50)
    print("  欢迎使用 douyin-agent！首次使用需要简单设置")
    print("=" * 50 + "\n")

    config = {}

    fmt = _ask_choice(
        "数据查看时希望以什么格式展示？",
        [
            ("text_table", "文字 + 表格（推荐）"),
            ("text_only", "纯文字描述"),
            ("chart", "HTML 可视化图表"),
        ],
        default="text_table",
    )
    config["data_format"] = fmt

    pub = _ask_choice(
        "发布视频后希望怎么处理？",
        [
            ("fire_and_forget", "发完即走，不追踪审核（推荐）"),
            ("poll_until_result", "轮询直到出审核结果"),
        ],
        default="fire_and_forget",
    )
    config["publish_mode"] = pub

    daily = _ask_number(
        "每日最多允许自动发布几条视频？(1-20)",
        min_val=1, max_val=20, default=10,
    )
    rate = config.setdefault("rate_limit", {})
    rate["max_daily_publishes"] = daily

    interval = _ask_number(
        "两次发布之间最少间隔多少秒？(5-120)",
        min_val=5, max_val=120, default=30,
    )
    rate["min_interval_seconds"] = interval

    save_config(config)

    print("\n设置完成！配置已保存到", CONFIG_FILE)
    return load_config()


def _ask_choice(question: str, options: list, default: str = "") -> str:
    """交互式选择题"""
    print(f"\n{question}")
    for i, (val, label) in enumerate(options, 1):
        marker = "->" if val == default else "  "
        print(f"  {marker} {i}. {label}")

    while True:
        raw = input(f"请选择 [1-{len(options)}] (默认 {options[0][1]}): ").strip()
        if not raw:
            return options[0][0]
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(options):
                return options[idx][0]
        except ValueError:
            pass
        print(f"请输入 1-{len(options)} 之间的数字")


def _ask_number(question: str, min_val: int, max_val: int, default: int) -> int:
    """交互式数字输入"""
    while True:
        raw = input(f"{question} [默认 {default}]: ").strip()
        if not raw:
            return default
        try:
            n = int(raw)
            if min_val <= n <= max_val:
                return n
            print(f"请输入 {min_val}-{max_val} 之间的数字")
        except ValueError:
            print("请输入有效数字")


# ============================================================
# 4. Agent 引导接口
# ============================================================

def generate_wizard_prompt() -> str:
    """生成引导提示文本"""
    return (
        "\n检测到你首次使用 douyin-agent！\n\n"
        "为了更好地为你服务，需要确认几个简单的偏好：\n\n"
        "1. 数据格式：查看数据时你更喜欢哪种方式？\n"
        "   A: 文字+表格（推荐）  B: 纯文字  C: HTML 图表\n\n"
        "2. 发布策略：发完视频后要不要等审核结果？\n"
        "   A: 发完就走（推荐）  B: 轮询到出结果\n\n"
        "3. 频率限制：每天最多自动发几条？（默认10条）\n"
        "4. 操作间隔：两次发布最少间隔几秒？（默认30秒）\n\n"
        "回复你的选择即可，如 'A B 10 30' 或直接说你的想法。"
    )


def parse_wizard_response(user_input: str) -> dict:
    """解析用户的引导回答，返回配置字典"""
    text = user_input.strip().lower()
    config = {}

    if any(kw in text for kw in ["图表", "html", "chart", "c"]):
        config["data_format"] = "chart"
    elif any(kw in text for kw in ["纯文", "只要文字", "text_only", "b"]):
        config["data_format"] = "text_only"
    else:
        config["data_format"] = "text_table"

    if any(kw in text for kw in ["轮询", "等结果", "poll", "b"]):
        config["publish_mode"] = "poll_until_result"
    else:
        config["publish_mode"] = "fire_and_forget"

    numbers = re.findall(r'\d+', text)
    if len(numbers) >= 1:
        rl = config.setdefault("rate_limit", {})
        try:
            rl["max_daily_publishes"] = max(1, min(20, int(numbers[0])))
        except ValueError:
            pass
    if len(numbers) >= 2:
        rl = config.setdefault("rate_limit", {})
        try:
            val = int(numbers[1])
            if val >= 60:
                rl["min_interval_seconds"] = max(60, min(3600, val))
            else:
                log.debug(f"跳过疑似误提取的间隔值: {val}（小于 60 秒）")
        except ValueError:
            pass

    return config


# ============================================================
# 5. 日志（便携版：输出到 stdout）
# ============================================================

class _Log:
    def debug(self, msg):
        print(f"[DEBUG] {msg}")
    def info(self, msg):
        print(f"[INFO] {msg}")
    def warning(self, msg):
        print(f"[WARN] {msg}")
    def error(self, msg):
        print(f"[ERROR] {msg}")

log = _Log()


# ============================================================
# CLI 入口
# ============================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(description="douyin-agent 配置管理")
    sub = parser.add_subparsers(dest="action")

    sub.add_parser("show", help="显示当前有效配置")
    sub.add_parser("init", help="首次设置引导")

    p_set = sub.add_parser("set", help="修改单个配置项")
    p_set.add_argument("--key", required=True)
    p_set.add_argument("--value", required=True)

    sub.add_parser("reset", help="恢复默认配置")

    args = parser.parse_args()

    if args.action == "show":
        cfg = load_config()
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    elif args.action == "init":
        if is_first_time():
            cfg = run_wizard_interactive()
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
        else:
            print("已存在配置。先运行 reset 再运行 init 可重新配置。")
    elif args.action == "set":
        cfg = load_config()
        keys = args.key.split(".")
        target = cfg
        for k in keys[:-1]:
            target = target.setdefault(k, {})
        val_str = args.value
        try:
            val = json.loads(val_str)
        except json.JSONDecodeError:
            if val_str.lower() == "true":
                val = True
            elif val_str.lower() == "false":
                val = False
            else:
                try:
                    val = int(val_str)
                except ValueError:
                    try:
                        val = float(val_str)
                    except ValueError:
                        val = val_str
        target[keys[-1]] = val
        save_config(cfg)
        print(f"已设置 {args.key} = {val}")
    elif args.action == "reset":
        if CONFIG_FILE.exists():
            CONFIG_FILE.unlink()
            print("已恢复为默认配置。运行 init 可重新设置。")
        else:
            print("当前就是默认配置。")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
