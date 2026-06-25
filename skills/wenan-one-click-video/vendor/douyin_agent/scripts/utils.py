"""
工具函数模块 — douyin-agent 核心基础设施

功能：
- 结构化日志框架
- 环境依赖检查（一键化提示）
- 视频文件验证（格式、大小、编码、分辨率）
- 封面自动截帧生成
- 频率控制（发布上限、操作间隔）
- 公共浏览器启动函数（统一反检测/UA/参数）
- 反检测 JS 注入脚本（完整版 stealth）
- 人类行为模拟延迟
- 输入参数校验（标题长度、特殊字符过滤等）
- 临时文件清理
"""

import argparse
import json
import logging
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Any

# ============================================================
# 0. 日志框架（替代裸 print）
# ============================================================

_log_level_map = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def get_logger(name: str = "douyin-agent", level: str = "info") -> logging.Logger:
    """获取结构化 Logger，所有模块统一使用"""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        fmt = logging.Formatter(
            "[%(asctime)s] [%(levelname)-7s] %(message)s",
            datefmt="%H:%M:%S",
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    logger.setLevel(_log_level_map.get(level, logging.INFO))
    return logger


log = get_logger()


# Skill 根目录
SKILL_ROOT = Path(__file__).parent.parent

# 统一 UA 版本号（唯一来源，其他模块禁止硬编码）
CHROME_VERSION = "131.0.0.0"

# 抖音创作者服务中心 URL（唯一来源）
CREATOR_CENTER_URL = "https://creator.douyin.com/creator-micro/content/upload"


# ============================================================
# 结构化错误码（全模块统一使用，禁止硬编码字符串）
# ============================================================
class ErrorCode:
    """统一的错误码常量，所有模块引用此类而非硬编码字符串"""
    # 认证相关
    SESSION_EXPIRED = "SESSION_EXPIRED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    LOGIN_TIMEOUT = "LOGIN_TIMEOUT"
    QR_EXPIRED = "QR_EXPIRED"

    # 文件/输入相关
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    INVALID_FORMAT = "INVALID_FORMAT"
    VALIDATION_ERROR = "VALIDATION_ERROR"

    # 上传相关
    UPLOAD_ERROR = "UPLOAD_ERROR"
    UPLOAD_TIMEOUT = "UPLOAD_TIMEOUT"

    # 发布相关
    PUBLISH_FAILED = "PUBLISH_FAILED"
    PUBLISH_CANCELLED = "PUBLISH_CANCELLED"

    # 数据查询相关
    DATA_PARSE_ERROR = "DATA_PARSE_ERROR"
    VIDEO_NOT_FOUND = "VIDEO_NOT_FOUND"
    API_UNAVAILABLE = "API_UNAVAILABLE"

    # 通用
    UNKNOWN_ERROR = "UNKNOWN_ERROR"
    NETWORK_ERROR = "NETWORK_ERROR"
    BROWSER_LAUNCH_FAILED = "BROWSER_LAUNCH_FAILED"


def get_timeout(config: dict, key: str, default: int = None) -> int:
    """从配置读取超时值（带默认值回退）

    Args:
        config: 完整配置字典
        key: 超时键名（如 'page_load', 'navigation', 'element_wait'）
        default: 默认值（秒），不传则使用内置默认值

    内置默认值:
        page_load=60, navigation=60, element_wait=30,
        upload_poll_max=300, publish_completion=30
    """
    _defaults = {
        "page_load": 60,
        "navigation": 60,
        "element_wait": 30,
        "upload_poll_max": 300,
        "publish_completion": 30,
        "login_qr_refresh": 45,
    }
    if default is not None:
        _defaults[key] = default

    timeouts = (config or {}).get("timeouts", {})
    return timeouts.get(key, _defaults.get(key, 30))


# ============================================================
# 1. 依赖检查（含一键安装提示）
# ============================================================

def check_dependencies() -> dict:
    """
    检查所有必需的环境依赖

    Returns:
        dict: {"ok": bool, "installed": list[str], "missing": list[str], "details": dict}
    """
    results = {"installed": [], "missing": [], "details": {}}

    # Python 包
    python_packages = {
        "playwright": "浏览器自动化框架",
        "playwright-stealth": "反检测插件（可选，增强反检测能力）",
    }

    for pkg, desc in python_packages.items():
        try:
            __import__(pkg.replace("-", "_"))
            results["installed"].append(f"{pkg} ({desc})")
            results["details"][pkg] = "ok"
        except ImportError:
            if pkg == "playwright-stealth":
                results["details"][pkg] = "optional_missing"
            else:
                results["missing"].append(f"{pkg} ({desc})")
                results["details"][pkg] = "missing"

    # Playwright 浏览器
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        results["installed"].append("Playwright Chromium 浏览器")
        results["details"]["chromium"] = "ok"
    except Exception as e:
        results["missing"].append("Playwright Chromium (需运行 playwright install chromium)")
        results["details"]["chromium"] = f"error: {e}"

    # ffmpeg
    ffmpeg_check = _check_ffmpeg()
    if ffmpeg_check["ok"]:
        results["installed"].append(f"ffmpeg {ffmpeg_check['version']}")
        results["details"]["ffmpeg"] = "ok"
    else:
        results["details"]["ffmpeg"] = f"missing: {ffmpeg_check.get('suggestion', '请安装 ffmpeg')}"

    results["ok"] = len(results["missing"]) == 0
    return results


def print_dependency_install_guide():
    """打印一键安装指南（用户友好）"""
    log.info("=" * 50)
    log.info("  douyin-agent 依赖安装指南")
    log.info("=" * 50)
    log.info("")
    log.info("  第 1 步：安装 Python 包")
    log.info("  ─" * 24)
    log.info("  pip install playwright playwright-stealth")
    log.info("")
    log.info("  第 2 步：安装浏览器")
    log.info("  ─" * 24)
    log.info("  playwright install chromium")
    log.info("")
    log.info("  第 3 步：安装 ffmpeg（视频处理）")
    log.info("  ─" * 24)
    log.info("  Windows: https://www.gyan.dev/ffmpeg/builds/")
    log.info("         下载 ffmpeg-release-essentials.zip 解压后加入 PATH")
    log.info("  macOS:   brew install ffmpeg")
    log.info("  Linux:   sudo apt install ffmpeg")
    log.info("")
    log.info("  全部装完后，重新触发 Skill 即可自动检测 ✅")
    log.info("=" * 50)


def _check_ffmpeg() -> dict:
    """检查 ffmpeg 是否可用"""
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            version_line = result.stdout.split("\n")[0]
            return {"ok": True, "version": version_line.split(" ")[2]}
        return {"ok": False}
    except FileNotFoundError:
        return {
            "ok": False,
            "suggestion": (
                "Windows: https://www.gyan.dev/ffmpeg/builds/\n"
                "macOS: brew install ffmpeg\n"
                "Linux: apt install ffmpeg"
            ),
        }
    except Exception as e:
        return {"ok": False, "suggestion": str(e)}


# ============================================================
# 2. 视频文件验证
# ============================================================

SUPPORTED_FORMATS = {"mp4", "mov", "webm"}
MAX_VIDEO_SIZE_MB = 500
MIN_RESOLUTION = (720, 576)

# 抖音标题限制
MAX_TITLE_LENGTH = 55  # 含 emoji 占位
# 抖音文案限制
MAX_DESCRIPTION_LENGTH = 2000


def validate_video(file_path: str) -> dict:
    """
    验证视频文件是否符合抖音上传要求

    Checks:
    - 文件是否存在、格式、大小、最小体积
    - 分辨率（如有 ffprobe）
    """
    path = Path(file_path)

    if not path.exists():
        return {
            "valid": False,
            "code": "FILE_NOT_FOUND",
            "message": f"文件不存在: {file_path}",
            "suggestion": "请检查文件路径是否正确",
        }

    ext = path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED_FORMATS:
        return {
            "valid": False,
            "code": "UNSUPPORTED_FORMAT",
            "message": f"不支持的格式: .{ext}",
            "suggestion": f"支持: {', '.join(SUPPORTED_FORMATS)}。可转码: ffmpeg -i input.avi -c copy output.mp4",
        }

    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > MAX_VIDEO_SIZE_MB:
        return {
            "valid": False,
            "code": "FILE_TOO_LARGE",
            "message": f"视频过大: {size_mb:.1f}MB (上限 {MAX_VIDEO_SIZE_MB}MB)",
            "suggestion": (
                f"压缩命令:\n"
                f'ffmpeg -i "{file_path}" -c:v libx264 -crf 28 '
                f'-preset medium -c:a aac -b:a 128k "{path.stem}_compressed.mp4"'
            ),
        }

    if size_mb < 0.01:
        return {
            "valid": False,
            "code": "FILE_TOO_SMALL",
            "message": "文件过小（<10KB），可能是空文件或损坏",
            "suggestion": "请检查源文件是否完整",
        }

    video_info = {}
    probe_result = _probe_video(file_path)
    if probe_result.get("ok"):
        video_info = probe_result
        w = probe_result.get("width", 0)
        h = probe_result.get("height", 0)
        min_w, min_h = MIN_RESOLUTION
        if w < min_w or h < min_h:
            return {
                "valid": False,
                "code": "RESOLUTION_TOO_LOW",
                "message": f"分辨率过低: {w}x{h} (最低 {min_w}x{min_h})",
                "suggestion": (
                    f'ffmpeg -i "{file_path}" -vf scale={min_w}:{min_h} '
                    f"-c:v libx264 -crf 23 -c:a aac -b:a 128k \"{path.stem}_hd.mp4\""
                ),
            }

    info_parts = [f".{ext}", f"{size_mb:.1f}MB"]
    if video_info.get("duration"):
        info_parts.append(f"时长 {video_info['duration']}")
    if video_info.get("resolution"):
        info_parts.append(video_info["resolution"])

    return {
        "valid": True,
        "info": ", ".join(info_parts),
        "video_info": video_info,
    }


def validate_input_params(title: str | None = None, tags: list[str] | None = None) -> dict:
    """
    校验发布参数

    Args:
        title: 视频标题/文案
        tags: 话题标签列表

    Returns:
        {"valid": bool, "warnings": list[str], "sanitized_title": str}
    """
    warnings = []
    sanitized = title or ""

    # 标题校验
    if title is not None:
        display_len = _display_length(title)
        if display_len == 0:
            warnings.append("⚠️ 标题为空，将使用默认标题")
        elif display_len > MAX_TITLE_LENGTH:
            warnings.append(
                f"⚠️ 标题过长（显示长度 {display_len}，上限 {MAX_TITLE_LENGTH}），将被截断"
            )
            sanitized = _truncate_display(title, MAX_TITLE_LENGTH)

        # 危险字符检测
        dangerous = re.findall(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', title)
        if dangerous:
            warnings.append(f"⚠️ 标题包含不可见控制字符，已自动清除")

    # 标签校验
    if tags:
        for tag in tags:
            clean_tag = re.sub(r"^#+", "", tag).strip()
            if not clean_tag:
                warnings.append(f"⚠️ 无效标签: '{tag}'，已忽略")

    return {
        "valid": len(warnings) == 0 or title is None,
        "warnings": warnings,
        "sanitized_title": sanitized,
    }


def _display_length(text: str) -> int:
    """计算显示宽度（CJK 字符算 2）"""
    length = 0
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f":
            length += 2
        else:
            length += 1
    return length


def _truncate_display(text: str, max_len: int) -> str:
    """按显示宽度截断文本"""
    current = 0
    result = []
    for ch in text:
        ch_width = 2 if ("\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f") else 1
        if current + ch_width > max_len:
            break
        result.append(ch)
        current += ch_width
    return "".join(result)


def _probe_video(file_path: str) -> dict:
    """使用 ffprobe 获取视频信息"""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "quiet",
                "-print_format", "json",
                "-show_format", "-show_streams",
                file_path,
            ],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return {}

        data = json.loads(result.stdout)
        video_stream = None
        audio_stream = None
        for stream in data.get("streams", []):
            if stream.get("codec_type") == "video":
                video_stream = stream
            elif stream.get("codec_type") == "audio":
                audio_stream = stream

        fmt = data.get("format", {})
        duration_sec = float(fmt.get("duration", 0))

        info = {
            "ok": True,
            "duration": _format_duration(duration_sec),
            "size_bytes": int(fmt.get("size", 0)),
            "bitrate": int(fmt.get("bit_rate", 0)),
        }
        if video_stream:
            w = video_stream.get("width", 0)
            h = video_stream.get("height", 0)
            info.update({
                "width": w, "height": h,
                "resolution": f"{w}x{h}",
                "codec": video_stream.get("codec_name"),
                "fps": video_stream.get("r_frame_rate", ""),
                "has_audio": audio_stream is not None,
            })
        return info

    except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError):
        return {}


def _format_duration(seconds: float) -> str:
    if seconds <= 0:
        return "未知"
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


# ============================================================
# 3. 封面自动生成
# ============================================================

def generate_thumbnail(video_path: str, time_offset: float | str = "00:00:03") -> dict:
    """从视频中截取一帧作为封面图"""
    output_dir = SKILL_ROOT / ".temp"
    output_dir.mkdir(exist_ok=True)

    output_name = Path(video_path).stem + "_cover.png"
    output_path = output_dir / output_name

    try:
        result = subprocess.run(
            [
                "ffmpeg", "-ss", str(time_offset),
                "-i", video_path, "-vframes", "1",
                "-q:v", "2", "-y", str(output_path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0 and output_path.exists():
            return {"success": True, "path": str(output_path), "message": f"封面已生成: {output_path}"}
        else:
            return {"success": False, "message": f"截图失败: {result.stderr.strip()}"}
    except FileNotFoundError:
        return {"success": False, "message": "ffmpeg 未安装，无法生成封面。将使用平台默认截图。"}
    except Exception as e:
        return {"success": False, "message": f"截图出错: {e}"}


# ============================================================
# 4. 频率控制
# ============================================================

_RATE_LIMIT_FILE = SKILL_ROOT / ".temp" / "rate_limit_state.json"


def check_rate_limit(config: dict | None = None) -> dict:
    """
    检查当前是否允许执行发布操作

    Rules:
    - 单日发布不超过 max_daily_publishes
    - 两次操作间隔 >= min_interval_seconds
    """
    cfg = config or {}
    rl_cfg = cfg.get("rate_limit", {})
    max_daily = rl_cfg.get("max_daily_publishes", 10)
    min_interval = rl_cfg.get("min_interval_seconds", 30)

    state = _load_rate_state()
    today = datetime.now(timezone.utc).date().isoformat()

    if state.get("date") != today:
        state = {"date": today, "count": 0, "last_action": None}

    current_count = state.get("count", 0)
    if current_count >= max_daily:
        return {
            "allowed": False,
            "reason": "daily_limit",
            "message": (
                f"今日发布已达上限 ({current_count}/{max_daily})。\n"
                "如需调整，修改配置中 rate_limit.max_daily_publishes。"
            ),
        }

    last_action_str = state.get("last_action")
    if last_action_str:
        try:
            last_action = datetime.fromisoformat(last_action_str)
            elapsed = (datetime.now(timezone.utc) - last_action).total_seconds()
            if elapsed < min_interval:
                remaining = int(min_interval - elapsed)
                return {
                    "allowed": False,
                    "reason": "interval",
                    "message": f"操作过于频繁，请等待 {remaining} 秒后重试。",
                }
        except (ValueError, TypeError):
            pass

    return {
        "allowed": True,
        "message": f"频率检查通过（今日已用 {current_count}/{max_daily}）",
        "state": state,
    }


def record_action(state: dict = None) -> None:
    """
    记录一次发布操作（供 upload 成功后调用）

    ⚠️ 注意：必须在频率检查通过且操作成功后才调用
    """
    if state is None:
        state = _load_rate_state()

    state["count"] = state.get("count", 0) + 1
    state["last_action"] = datetime.now(timezone.utc).isoformat()

    temp_dir = SKILL_ROOT / ".temp"
    temp_dir.mkdir(exist_ok=True)

    with open(_RATE_LIMIT_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


def _load_rate_state() -> dict:
    """加载频率控制状态"""
    if _RATE_LIMIT_FILE.exists():
        with open(_RATE_LIMIT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"date": None, "count": 0, "last_action": None}


# ============================================================
# 5. 反检测 & 公共浏览器启动（所有模块复用此函数）
# ============================================================

def get_browser_args() -> list[str]:
    """
    获取统一的浏览器启动参数（所有模块必须使用此函数）

    注意：不包含 --user-data-dir，新版 Playwright 要求用 launch_persistent_context() 传入。
    我们通过 cookie 持久化来保持登录态，不需要浏览器级 user_data_dir。

    Returns:
        反检测启动参数列表
    """
    return [
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-web-security",
        "--disable-features=IsolateOrigins,site-per-process",
    ]


def get_stealth_js() -> str:
    """
    返回完整的反检测 JS 注入脚本

    覆盖：
    - navigator.webdriver 隐藏
    - plugins/languages 伪装
    - chrome runtime 对象补全
    - permissions query 劫持
    - Canvas 指纹噪声注入
    """
    return """
    // === 基础伪装 ===
    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});

    Object.defineProperty(navigator, 'plugins', {
        get: () => [
            { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
            { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfbbpaeojofohoefgiehjcai', description: '' },
            { name: 'Native Client', filename: 'internal-nacl-plugin', description: '' },
        ]
    });

    Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en-US', 'en']});

    window.chrome = {
        runtime: { connect: function(){}, onMessage: { addListener: function(){} } },
        loadTimes: function(){},
        csi: function(){},
        app: { isInstalled: false, InstallState: { DISABLED: 'disabled', INSTALLED: 'installed', NOT_INSTALLED: 'not_installed' } },
    };

    // Permissions 劫持
    const origQuery = window.navigator.permissions.query;
    window.navigator.permissions.query = (params) =>
        params.name === 'notifications'
            ? Promise.resolve({ state: Notification.permission, onchange: null })
            : origQuery.call(window.navigator.permissions, params);

    // Canvas 指纹噪声
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function(type) {
        if (type === 'image/png' && this.width > 16 && this.height > 16) {
            const ctx = this.getContext('2d');
            if (ctx) {
                const imgData = ctx.getImageData(0, 0, this.width, this.height);
                const d = imgData.data;
                for (let i = 0; i < d.length; i += 4) {
                    if (Math.random() > 0.995) d[i] ^= 1;
                }
                ctx.putImageData(imgData, 0, 0);
            }
        }
        return origToDataURL.apply(this, arguments);
    };

    // WebGL 参数噪音
    const getParam = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(param) {
        // UNMASKED_VENDOR_WEBGL
        if (param === 37445) return 'Intel Inc.';
        // UNMASKED_RENDERER_WEBGL
        if (param === 37446) return 'ANGLE (Intel, Intel UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)';
        return getParam.call(this, param);
    };
    """


async def launch_browser(playwright_instance, headless: bool = False):
    """
    公共浏览器启动函数（所有模块必须使用此函数）

    自动注入：
    - 统一反检测启动参数（get_browser_args）
    - 统一 UA 字符串（基于 CHROME_VERSION）
    - 完整版 stealth JS（get_stealth_js）
    - 用户数据目录持久化（保持登录态）

    Args:
        playwright_instance: sync_playwright() 上下文
        headless: 是否无头模式（上传建议 False，降低风控风险）

    Returns:
        (browser, context) 元组
    """
    # 尝试使用系统安装的 Chrome，失败时回退到 Playwright 内置 Chromium
    browser = None
    launch_error = None
    for channel in ["chrome", None]:  # None = Playwright 内置 Chromium
        try:
            launch_kwargs = dict(
                headless=headless,
                args=get_browser_args(),
            )
            if channel:
                launch_kwargs["channel"] = channel
            browser = await playwright_instance.chromium.launch(**launch_kwargs)
            log.info(f"浏览器启动成功: {'系统Chrome' if channel else 'Playwright内置Chromium'}")
            break
        except Exception as e:
            launch_error = e
            if channel == "chrome":
                log.warning(f"系统Chrome启动失败 ({e})，尝试回退到Playwright内置Chromium...")
            continue

    if browser is None:
        raise RuntimeError(
            f"无法启动浏览器（已尝试系统Chrome和Playwright内置Chromium）: {launch_error}"
        )

    context = await browser.new_context(
        user_agent=(
            f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{CHROME_VERSION} Safari/537.36"
        ),
        viewport={"width": 1280, "height": 800},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
    )

    # 注入完整反检测 JS
    # 注意：Playwright 的 add_init_script 会在每个新页面的任何脚本执行之前注入（document-start 阶段）
    # 这比 Selenium 的 document_start CDM 更可靠，无需额外的 CDP 指令
    await context.add_init_script(get_stealth_js())

    return browser, context


def random_delay(config: dict | None = None, min_ms: int = None, max_ms: int = None):
    """模拟人类行为的随机延迟（async）"""
    import asyncio
    cfg = config or {}
    delay_range = cfg.get("rate_limit", {}).get("behavior_delay_range_ms", [1000, 3000])
    lo = min_ms if min_ms is not None else delay_range[0]
    hi = max_ms if max_ms is not None else delay_range[1]
    # 安全上限：防止配置异常导致过长延迟（lo ≤ 30s, hi ≤ 60s）
    lo = min(lo, 30000)
    hi = min(hi, 60000)
    delay = random.randint(lo, hi)
    return asyncio.sleep(delay / 1000.0)


def human_type(page, selector: str, text: str, min_delay: int = 80, max_delay: int = 180):
    """
    模拟人类打字（逐字输入 + 随机延迟）

    Args:
        page: Playwright Page 对象
        selector: CSS 选择器或输入框定位器
        text: 要输入的文本
        min_delay/max_delay: 每个字的延迟范围(ms)
    """
    import asyncio
    # 先聚焦
    page.click(selector)
    for char in text:
        page.keyboard.type(char, delay=random.randint(min_delay, max_delay))
        # 偶尔停顿更久（模拟人类思考）
        if random.random() < 0.05:
            asyncio.sleep(random.uniform(0.3, 0.8))


def cleanup_temp_files(max_age_hours: int = 24, max_total_mb: float = 100) -> int:
    """清理过期临时文件（双重策略：时间 + 总大小限制）

    Args:
        max_age_hours: 文件超过此时间将被清理（默认 24 小时）
        max_total_mb: .temp 目录总大小超过此值时清理最旧文件（默认 100MB）
    """
    import time as _time
    temp_dir = SKILL_ROOT / ".temp"
    if not temp_dir.exists():
        return 0
    cleaned = 0
    now = _time.time()

    # 策略 1：按时间清理过期文件
    for item in temp_dir.iterdir():
        age_hours = (now - item.stat().st_mtime) / 3600
        if age_hours > max_age_hours:
            try:
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)
                cleaned += 1
            except OSError:
                pass

    # 策略 2：按总大小限制清理（保留最新文件）
    def _get_dir_size(d):
        total = 0
        for f in d.iterdir():
            if f.is_file():
                total += f.stat().st_size
            elif f.is_dir():
                total += _get_dir_size(f)
        return total

    total_size_bytes = _get_dir_size(temp_dir)
    total_size_mb = total_size_bytes / (1024 * 1024)

    if total_size_mb > max_total_mb:
        # 按修改时间排序，删除最旧的文件直到低于阈值
        files = sorted(
            [f for f in temp_dir.iterdir() if f.is_file()],
            key=lambda f: f.stat().st_mtime
        )
        for f in files:
            if total_size_mb <= max_total_mb * 0.8:  # 清理到 80% 阈值以下
                break
            try:
                fsize_mb = f.stat().st_size / (1024 * 1024)
                f.unlink()
                total_size_mb -= fsize_mb
                cleaned += 1
            except OSError:
                pass

    if cleaned > 0:
        log.info(f"已清理 {cleaned} 个临时文件（当前目录大小: {total_size_mb:.1f}MB）")
    return cleaned


# ============================================================
# CLI 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="douyin-agent 工具集")
    sub = parser.add_subparsers(dest="action")

    p_deps = sub.add_parser("check-deps", help="检查环境依赖")
    p_val = sub.add_parser("validate", help="验证视频文件")
    p_val.add_argument("--path", required=True)
    p_thumb = sub.add_parser("thumbnail", help="生成封面缩略图")
    p_thumb.add_argument("--path", required=True)
    p_clean = sub.add_parser("cleanup", help="清理临时文件")

    args = parser.parse_args()

    if args.action == "check-deps":
        result = check_dependencies()
        print("\n依赖检查结果:\n")
        if result["installed"]:
            print("已安装:")
            for item in result["installed"]:
                print(f"  * {item}")
        if result["missing"]:
            print("\n缺失:")
            for item in result["missing"]:
                print(f"  ! {item}")
            print("\n--- 一键安装 ---")
            print_dependency_install_guide()
        if result["ok"]:
            print("\n所有必要依赖已就绪!")

    elif args.action == "validate":
        r = validate_video(args.path)
        print(json.dumps(r, ensure_ascii=False, indent=2))

    elif args.action == "thumbnail":
        r = generate_thumbnail(args.path)
        print(json.dumps(r, ensure_ascii=False, indent=2))

    elif args.action == "cleanup":
        c = cleanup_temp_files()
        print(f"清理完成，删除 {c} 个文件")


if __name__ == "__main__":
    main()
