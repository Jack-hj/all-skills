from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import shutil


DEFAULT_OUTPUT_ROOT = Path(os.environ.get("ONE_CLICK_OUTPUT_ROOT", r"D:\短视频\AI"))
NOTEBOOKLM_SERVER = Path(os.environ.get("NOTEBOOKLM_PPT_SERVER", "notebooklm-ppt-studio/scripts/server.py")).expanduser()
VOICEBOX_START = Path(os.environ.get("VOICEBOX_START_SCRIPT", "voicebox-local-synthesis/scripts/start.ps1")).expanduser()
VOICEBOX_API = os.environ.get("VOICEBOX_API", "http://127.0.0.1:3848/api/voicebox")
DEFAULT_VOICE_PROFILE_NAME = os.environ.get("ONE_CLICK_VOICE_PROFILE_NAME", "")
VIDEO_COMPOSER_BUILD = Path(os.environ.get("VIDEO_COMPOSER_BUILD", "compose-video/scripts/build_video.py")).expanduser()
VISUAL_ENGINE = os.environ.get("ONE_CLICK_VISUAL_ENGINE", "local").strip().lower()
DEFAULT_TARGET_DURATION = 45
DEFAULT_VOICE_SPEED = 1.0
DEFAULT_SOUND_EFFECTS_VOLUME = 45


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^\w\u4e00-\u9fff]+", "-", value, flags=re.UNICODE)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:48] or "one-click-video"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def http_json(url: str, payload: dict | None = None, method: str | None = None, timeout: int = 3600) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(url, data=data, headers=headers, method=method or ("POST" if payload is not None else "GET"))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
    return json.loads(raw) if raw else {}


def normalize_content(raw: dict) -> dict:
    script = str(raw.get("script") or "").strip()
    if len(script) < 20:
        raise ValueError("content.json must include a final script with at least 20 characters.")

    topic = str(raw.get("topic") or raw.get("video_title") or raw.get("cover_title") or "一键短视频").strip()
    cover_title = str(raw.get("cover_title") or raw.get("coverTitle") or topic).strip()
    video_title = str(raw.get("video_title") or raw.get("videoTitle") or cover_title).strip()
    keywords = raw.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [item.strip() for item in re.split(r"[#,\s，、]+", keywords) if item.strip()]
    keywords = [str(item).strip() for item in keywords if str(item).strip()]

    ppt_brief = str(raw.get("ppt_brief") or raw.get("pptBrief") or "").strip()
    if not ppt_brief:
        ppt_brief = (
            f"请基于这份短视频口播文案，生成真正 16:9 横版宽屏中文 PPT 页面。"
            f"视频标题：{video_title}。封面标题：{cover_title}。"
            "注意：PPT 页面本身必须是横版 16:9 构图，不要做 9:16 竖版页面，不要做手机竖屏海报。"
            "后续会把这套横版 PPT 作为 9:16 竖屏视频里的中间前景画面。"
            "要求观点清晰、重点突出、每页文字克制、横向布局明显。"
        )

    voice_text = str(raw.get("voice_text") or raw.get("voiceText") or script).strip()
    visual_titles = raw.get("visual_titles") or raw.get("visualTitles") or []
    if isinstance(visual_titles, str):
        visual_titles = [item.strip() for item in re.split(r"\n+|[|｜]", visual_titles) if item.strip()]
    visual_titles = [str(item).strip() for item in visual_titles if str(item).strip()]
    broll_videos = raw.get("broll_videos") or raw.get("brollVideos") or []
    if isinstance(broll_videos, str):
        broll_videos = [item.strip() for item in re.split(r"\n+|[|｜]", broll_videos) if item.strip()]
    normalized_broll = []
    for item in broll_videos:
        if isinstance(item, dict):
            path = str(item.get("path") or item.get("file") or "").strip()
            label = str(item.get("label") or item.get("name") or Path(path).stem).strip()
        else:
            path = str(item).strip()
            label = Path(path).stem
        if path:
            normalized_broll.append({"path": path, "label": label or Path(path).stem})
    try:
        target_duration = int(float(raw.get("target_duration") or raw.get("targetDuration") or DEFAULT_TARGET_DURATION))
    except (TypeError, ValueError):
        target_duration = DEFAULT_TARGET_DURATION
    target_duration = max(30, min(target_duration, 600))
    try:
        voice_speed = float(raw.get("voice_speed") or raw.get("voiceSpeed") or DEFAULT_VOICE_SPEED)
    except (TypeError, ValueError):
        voice_speed = DEFAULT_VOICE_SPEED
    voice_speed = max(0.85, min(voice_speed, 1.2))
    raw_sound_effects_enabled = raw.get(
        "sound_effects_enabled",
        raw.get("soundEffectsEnabled", False),
    )
    if isinstance(raw_sound_effects_enabled, bool):
        sound_effects_enabled = raw_sound_effects_enabled
    else:
        sound_effects_enabled = str(raw_sound_effects_enabled).strip().lower() not in {
            "0",
            "false",
            "no",
            "off",
            "disabled",
        }
    raw_sound_effects_volume = raw.get("sound_effects_volume")
    if raw_sound_effects_volume is None:
        raw_sound_effects_volume = raw.get("soundEffectsVolume")
    if raw_sound_effects_volume in {None, ""}:
        raw_sound_effects_volume = DEFAULT_SOUND_EFFECTS_VOLUME
    try:
        sound_effects_volume = int(round(float(raw_sound_effects_volume)))
    except (TypeError, ValueError):
        sound_effects_volume = DEFAULT_SOUND_EFFECTS_VOLUME
    sound_effects_volume = max(0, min(sound_effects_volume, 100))
    return {
        "topic": topic,
        "script": script,
        "cover_title": cover_title,
        "video_title": video_title,
        "keywords": keywords,
        "xiaohongshu_note": str(raw.get("xiaohongshu_note") or raw.get("xiaohongshuNote") or "").strip(),
        "ppt_brief": ppt_brief,
        "voice_text": voice_text,
        "preserve_script": bool(raw.get("preserve_script") or raw.get("preserveScript")),
        "cover_image_path": str(raw.get("cover_image_path") or raw.get("coverImagePath") or "").strip(),
        "visual_titles": visual_titles,
        "broll_videos": normalized_broll,
        "target_duration": target_duration,
        "voice_speed": voice_speed,
        "sound_effects_enabled": sound_effects_enabled,
        "sound_effects_volume": sound_effects_volume,
        "opening_sound_effect_path": str(
            raw.get("opening_sound_effect_path")
            or raw.get("openingSoundEffectPath")
            or ""
        ).strip(),
        "transition_sound_effect_path": str(
            raw.get("transition_sound_effect_path")
            or raw.get("transitionSoundEffectPath")
            or ""
        ).strip(),
    }


def narration_weight(text: str) -> int:
    total = 0.0
    for char in text:
        if char.isspace():
            continue
        total += 0.55 if ord(char) < 128 else 1.0
    return round(total)


def script_units(text: str) -> list[str]:
    paragraphs = [item.strip() for item in re.split(r"\n\s*\n", text) if item.strip()]
    if len(paragraphs) >= 4:
        return paragraphs
    return [item.strip() for item in re.split(r"(?<=[。！？!?；;])\s*|\n+", text) if item.strip()]


def unit_importance(text: str, index: int, total: int) -> float:
    score = 1.0
    if index == 0:
        score += 8.0
    if index == total - 1:
        score += 7.0
    if re.search(r"\d|Token|token|美元|%|倍", text):
        score += 3.0
    if re.search(r"真正|关键|意味着|未来|成本|所以|重点|结论|不是|而是|系统", text):
        score += 2.5
    score += min(narration_weight(text) / 80, 1.5)
    return score


def fit_content_to_duration(content: dict, target_duration: int | None = None) -> dict:
    target = max(30, min(int(target_duration or content["target_duration"]), 600))
    speed = float(content.get("voice_speed") or DEFAULT_VOICE_SPEED)
    budget = max(100, round(target * 4.6 * speed))
    original = content["script"].strip()
    if content.get("preserve_script"):
        content["target_duration"] = target
        content["duration_adjustment"] = {
            "trimmed": False,
            "preserved": True,
            "original_weight": narration_weight(original),
            "final_weight": narration_weight(original),
            "budget": budget,
        }
        return content
    if narration_weight(original) <= budget:
        content["target_duration"] = target
        content["duration_adjustment"] = {
            "trimmed": False,
            "original_weight": narration_weight(original),
            "final_weight": narration_weight(original),
            "budget": budget,
        }
        return content

    units = script_units(original)
    ranked = sorted(
        range(len(units)),
        key=lambda index: unit_importance(units[index], index, len(units)),
        reverse=True,
    )
    selected: set[int] = set()
    used = 0
    for index in ranked:
        weight = narration_weight(units[index])
        if not selected or used + weight <= budget:
            selected.add(index)
            used += weight
    if len(units) > 1:
        selected.add(0)
        selected.add(len(units) - 1)

    ordered: list[str] = []
    used = 0
    for index, unit in enumerate(units):
        if index not in selected:
            continue
        weight = narration_weight(unit)
        if ordered and used + weight > round(budget * 1.08):
            continue
        ordered.append(unit)
        used += weight

    shortened = "\n\n".join(ordered).strip()
    if narration_weight(shortened) > round(budget * 1.12):
        shortened = shortened[:budget].rstrip("，,；;：: ") + "。"
    content["original_script"] = original
    content["script"] = shortened
    content["voice_text"] = shortened
    content["target_duration"] = target
    content["duration_adjustment"] = {
        "trimmed": True,
        "original_weight": narration_weight(original),
        "final_weight": narration_weight(shortened),
        "budget": budget,
    }
    return content


def create_task_dir(output_root: Path, content: dict) -> Path:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    task_dir = output_root / f"{slugify(content['video_title'])}-{timestamp}"
    task_dir.mkdir(parents=True, exist_ok=True)
    return task_dir


def write_content_files(task_dir: Path, content: dict) -> None:
    write_json(task_dir / "content.json", content)
    if content.get("original_script"):
        (task_dir / "script-original.txt").write_text(content["original_script"], encoding="utf-8")
    (task_dir / "script.txt").write_text(content["script"], encoding="utf-8")
    (task_dir / "cover_title.txt").write_text(content["cover_title"], encoding="utf-8")
    (task_dir / "video_title.txt").write_text(content["video_title"], encoding="utf-8")
    (task_dir / "keywords.txt").write_text("#".join(content["keywords"]), encoding="utf-8")
    (task_dir / "xiaohongshu_note.txt").write_text(content["xiaohongshu_note"], encoding="utf-8")


def find_local_font() -> str | None:
    candidates: list[Path] = []
    custom_font = os.environ.get("ONE_CLICK_VISUAL_FONT", "").strip()
    if custom_font:
        candidates.append(Path(custom_font))
    candidates.extend([
        Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
        Path(r"C:\Windows\Fonts\simfang.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ])
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def split_visual_segments(text: str, max_segments: int = 5) -> list[str]:
    slide_count = choose_visual_slide_count(text, max_segments=max_segments)
    return segment_script_like_composer(text, slide_count)


def clean_text_for_visual_weight(text: str) -> str:
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def split_subtitle_blocks_like_composer(script_text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", script_text.replace("\r\n", "\n")).strip()
    if not text:
        return []
    sentences: list[str] = []
    buffer: list[str] = []
    closing_quotes = set('”’"\')）】》」』')
    sentence_marks = set("。！？!?；;，,：:")
    index = 0
    while index < len(text):
        char = text[index]
        buffer.append(char)
        if char in sentence_marks:
            lookahead = index + 1
            while lookahead < len(text) and text[lookahead] in closing_quotes:
                buffer.append(text[lookahead])
                lookahead += 1
            segment = "".join(buffer).strip()
            if segment:
                sentences.append(segment)
            buffer = []
            index = lookahead
            continue
        if char == "\n":
            segment = "".join(buffer).strip()
            if segment:
                sentences.append(segment)
            buffer = []
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        sentences.append(tail)
    return sentences or [text]


def segment_script_like_composer(script_text: str, slide_count: int) -> list[str]:
    if slide_count <= 0:
        return []
    blocks = [block.strip() for block in re.split(r"\n\s*\n", script_text) if block.strip()]
    if not blocks:
        blocks = [line.strip() for line in script_text.splitlines() if line.strip()]
    if not blocks:
        blocks = [""]
    if len(blocks) == slide_count:
        return blocks
    if len(blocks) > slide_count:
        merged: list[str] = []
        for index in range(slide_count):
            start = round(index * len(blocks) / slide_count)
            end = round((index + 1) * len(blocks) / slide_count)
            merged.append("\n\n".join(blocks[start:end]).strip())
        return merged
    sentences = split_subtitle_blocks_like_composer(script_text)
    if len(sentences) >= slide_count:
        grouped: list[str] = []
        for index in range(slide_count):
            start = round(index * len(sentences) / slide_count)
            end = round((index + 1) * len(sentences) / slide_count)
            grouped.append("".join(sentences[start:end]).strip())
        return grouped
    expanded = blocks[:]
    while len(expanded) < slide_count:
        expanded.append("")
    return expanded[:slide_count]


def choose_visual_slide_count(script_text: str, max_segments: int = 8) -> int:
    sentences = split_subtitle_blocks_like_composer(script_text)
    clean_len = len(clean_text_for_visual_weight(script_text))
    # Short videos feel static when a 25-35s script collapses to only four pages.
    # Prefer sentence-level variety, while still capping the visual rhythm.
    if len(sentences) >= 4:
        return min(max(4, len(sentences)), max_segments)
    target = max(4, min(max_segments, round(clean_len / 38)))
    return max(1, min(len(sentences) or 1, max_segments))


def classify_visual_segment(segment: str, index: int) -> str:
    if re.search(r"成本|收费|价格|贵|便宜|美元|不是用来|值得", segment):
        return "warning"
    if extract_visual_numbers(segment):
        return "metric"
    if re.search(r"过去|以前|现在|不再|而是|不是", segment):
        return "compare"
    if re.search(r"未来|协作|目标|规则|验收|系统|流程|推进", segment):
        return "flow"
    return ["statement", "compare", "metric", "flow"][index % 4]


def extract_visual_title(segment: str, fallback: str, index: int) -> str:
    rules = [
        (r"成本|收费|价格|两倍|美元", "强，但更贵"),
        (r"100万|1M|12\.8万|128k|Token|token", "上下文拉到项目级"),
        (r"Claude Fable 5|Fable 5", "Fable 5来了"),
        (r"又一个|低估|更聪明", "不只是更聪明"),
        (r"实习生|一步", "别再当实习生用"),
        (r"长期|长周期|复杂任务", "能扛长周期项目"),
        (r"随便聊天|简单任务|便宜模型", "别拿它闲聊"),
        (r"目标|规则|验收|自己.*推进", "人定标准，AI推进"),
        (r"提示词|系统|重新设计", "差距在系统设计"),
        (r"自动化|文案|画面|声音|合成", "短视频链路自动化"),
        (r"剪辑|卡住|重新来一遍", "难点不是剪辑"),
    ]
    for pattern, title in rules:
        if re.search(pattern, segment, flags=re.IGNORECASE):
            return title
    first = re.split(r"[。！？!?；;，,：:\n]", segment.strip())[0].strip()
    first = re.sub(r"^(但|而|所以|这意味着什么|简单说|真正)", "", first).strip()
    return first[:14] or fallback or f"关键点 {index + 1}"


def extract_visual_numbers(segment: str) -> list[str]:
    patterns = [
        r"\d+(?:\.\d+)?\s*(?:万|千|亿)?\s*(?:Token|token|美元|倍|%|分钟|小时|天)?",
        r"\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?",
    ]
    numbers: list[str] = []
    for pattern in patterns:
        for match in re.findall(pattern, segment):
            value = re.sub(r"\s+", "", match).strip()
            if value == "5" and re.search(r"Fable\s*5|Claude\s*Fable\s*5", segment, flags=re.IGNORECASE):
                continue
            if re.fullmatch(r"\d+", value) and len(value) <= 1:
                continue
            if value and value not in numbers:
                numbers.append(value)
    return numbers[:3]


def shorten_visual_body(text: str, max_chars: int = 92) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars]
    for mark in ["。", "；", "，", "、", " "]:
        pos = cut.rfind(mark)
        if pos >= max_chars * 0.55:
            return cut[: pos + 1].strip()
    return cut.rstrip() + "..."


def wrap_visual_text(text: str, max_units: int) -> list[str]:
    lines: list[str] = []
    current = ""
    units = 0.0
    for char in text:
        weight = 0.55 if ord(char) < 128 else 1.0
        if current and units + weight > max_units:
            lines.append(current.strip())
            current = char
            units = weight
        else:
            current += char
            units += weight
    if current.strip():
        lines.append(current.strip())
    return lines


def draw_wrapped(
    draw,
    xy: tuple[int, int],
    text: str,
    font,
    fill,
    max_units: int,
    line_gap: int = 12,
    max_lines: int | None = None,
) -> int:
    x, y = xy
    lines = wrap_visual_text(text, max_units)
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip("。！？!?；;，, ") + "..."
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        bbox = draw.textbbox((x, y), line, font=font)
        y += (bbox[3] - bbox[1]) + line_gap
    return y


def generate_local_visual_pages(task_dir: Path, content: dict) -> dict:
    from PIL import Image, ImageDraw, ImageFont, JpegImagePlugin

    _ = JpegImagePlugin

    visual_dir = task_dir / "local-visuals"
    visual_dir.mkdir(parents=True, exist_ok=True)
    font_path = find_local_font()
    if not font_path:
        raise RuntimeError("No usable font found for local visual rendering.")

    def font(size: int, bold: bool = False):
        return ImageFont.truetype(font_path, size=size)

    width, height = 1280, 720
    pages: list[Path] = []
    keywords = content.get("keywords") or []
    keyword_text = "  /  ".join(str(item) for item in keywords[:4])
    segments = split_visual_segments(content["script"], max_segments=8)
    custom_titles = content.get("visual_titles") or []
    accents = [
        (96, 211, 255),
        (129, 140, 248),
        (20, 184, 166),
        (245, 158, 11),
        (236, 72, 153),
        (34, 197, 94),
        (248, 113, 113),
        (168, 85, 247),
    ]
    slide_data = []
    for index, segment in enumerate(segments):
        title = custom_titles[index] if len(custom_titles) == len(segments) else extract_visual_title(segment, content["video_title"], index)
        slide_data.append(
            {
                "label": f"{index + 1:02d}",
                "title": title,
                "body": shorten_visual_body(segment),
                "footer": keyword_text or content["video_title"],
                "accent": accents[index % len(accents)],
                "kind": classify_visual_segment(segment, index),
                "numbers": extract_visual_numbers(segment),
            }
        )

    for index, item in enumerate(slide_data, start=1):
        image = Image.new("RGB", (width, height), (12, 18, 32))
        draw = ImageDraw.Draw(image)
        accent = item["accent"]

        for y in range(height):
            ratio = y / height
            base = (12, 18, 32)
            glow = tuple(int(base[i] * (1 - ratio) + max(accent[i] - 70, 0) * ratio * 0.42) for i in range(3))
            draw.line((0, y, width, y), fill=glow)

        kind = item["kind"]
        draw.rounded_rectangle((66, 54, 1214, 666), radius=34, outline=(45, 64, 89), width=2)
        draw.ellipse((895, -185, 1385, 305), fill=tuple(max(c // 4, 18) for c in accent))
        draw.ellipse((-220, 500, 330, 990), fill=(20, 30, 55))
        draw.rounded_rectangle((92, 82, 188, 128), radius=18, fill=accent)
        draw.text((115, 88), item["label"], font=font(24), fill=(8, 13, 23))
        draw.text((214, 90), kind.upper(), font=font(22), fill=(148, 163, 184))

        if kind == "metric":
            draw_wrapped(draw, (92, 164), item["title"], font(54), (248, 250, 252), 18, 14)
            numbers = item["numbers"] or ["1"]
            box_w = 310
            for offset, number in enumerate(numbers[:3]):
                x = 92 + offset * (box_w + 34)
                draw.rounded_rectangle((x, 314, x + box_w, 488), radius=28, fill=(15, 23, 42), outline=accent, width=3)
                number_size = 44 if len(number) > 7 else 52
                draw.text((x + 28, 350), number, font=font(number_size), fill=accent)
                draw.text((x + 30, 424), "关键信号", font=font(22), fill=(203, 213, 225))
            draw_wrapped(draw, (92, 532), item["body"], font(24), (226, 232, 240), 44, 9, max_lines=2)

        elif kind == "compare":
            draw_wrapped(draw, (92, 154), item["title"], font(54), (248, 250, 252), 18, 14)
            mid = len(item["body"]) // 2
            left_text = item["body"][:mid].strip()
            right_text = item["body"][mid:].strip()
            draw.rounded_rectangle((92, 310, 594, 548), radius=28, fill=(15, 23, 42), outline=(51, 65, 85), width=2)
            draw.rounded_rectangle((686, 310, 1188, 548), radius=28, fill=(15, 23, 42), outline=accent, width=3)
            draw.text((124, 338), "过去的用法", font=font(30), fill=(148, 163, 184))
            draw.text((718, 338), "现在的变化", font=font(30), fill=accent)
            draw_wrapped(draw, (124, 400), left_text, font(26), (226, 232, 240), 20, 10, max_lines=3)
            draw_wrapped(draw, (718, 400), right_text, font(26), (226, 232, 240), 20, 10, max_lines=3)
            draw.polygon([(620, 420), (660, 390), (660, 450)], fill=accent)

        elif kind == "flow":
            draw_wrapped(draw, (92, 150), item["title"], font(54), (248, 250, 252), 18, 14)
            labels = ["目标", "规则", "执行"]
            for offset, label in enumerate(labels):
                x = 120 + offset * 350
                draw.ellipse((x, 348, x + 112, 460), fill=accent if offset == 0 else (15, 23, 42), outline=accent, width=3)
                draw.text((x + 31, 382), label, font=font(25), fill=(8, 13, 23) if offset == 0 else (226, 232, 240))
                if offset < len(labels) - 1:
                    draw.line((x + 140, 404, x + 310, 404), fill=accent, width=5)
                    draw.polygon([(x + 310, 404), (x + 286, 390), (x + 286, 418)], fill=accent)
            draw_wrapped(draw, (92, 532), item["body"], font(25), (226, 232, 240), 44, 9, max_lines=2)

        elif kind == "warning":
            draw.rounded_rectangle((92, 152, 310, 206), radius=18, fill=(127, 29, 29))
            draw.text((120, 163), "注意成本", font=font(26), fill=(254, 226, 226))
            draw_wrapped(draw, (92, 246), item["title"], font(60), (254, 242, 242), 17, 14)
            draw.rounded_rectangle((92, 430, 1188, 552), radius=28, fill=(31, 41, 55), outline=(248, 113, 113), width=3)
            draw_wrapped(draw, (124, 458), item["body"], font(27), (226, 232, 240), 38, 10, max_lines=3)

        else:
            draw.text((92, 178), "核心判断", font=font(25), fill=(148, 163, 184))
            y = draw_wrapped(draw, (92, 232), item["title"], font(64), (248, 250, 252), 16, 16)
            y += 20
            draw.rounded_rectangle((92, y, 220, y + 9), radius=4, fill=accent)
            y += 44
            draw_wrapped(draw, (92, y), item["body"], font(30), (226, 232, 240), 34, 12, max_lines=4)
            for tick in range(5):
                draw.rounded_rectangle((936 + tick * 42, 532 - tick * 24, 958 + tick * 42, 590), radius=10, fill=accent)

        if item["footer"]:
            draw.text((92, 614), item["footer"], font=font(21), fill=(148, 163, 184))

        png_path = visual_dir / f"slide_{index:02d}.png"
        image.save(png_path)
        pages.append(png_path)

    pdf_path = visual_dir / "visual_pages.pdf"
    pil_pages = [Image.open(path).convert("RGB") for path in pages]
    pil_pages[0].save(pdf_path, save_all=True, append_images=pil_pages[1:], resolution=144)
    for page in pil_pages:
        page.close()

    result = {
        "ok": True,
        "engine": "local",
        "outputDir": str(visual_dir),
        "pptxPath": None,
        "pdfPath": str(pdf_path),
        "pageImages": [str(path) for path in pages],
        "slideCount": len(pages),
    }
    write_json(task_dir / "ppt_result.json", result)
    return result


def generate_short_video_visual_pages(task_dir: Path, content: dict) -> dict:
    from PIL import Image, ImageDraw, ImageFont, JpegImagePlugin

    _ = JpegImagePlugin

    visual_dir = task_dir / "local-visuals"
    visual_dir.mkdir(parents=True, exist_ok=True)
    font_path = find_local_font()
    if not font_path:
        raise RuntimeError("No usable font found for local visual rendering.")

    def font(size: int, bold: bool = False):
        return ImageFont.truetype(font_path, size=size)

    width, height = 1080, 1920
    pages: list[Path] = []
    keywords = [str(item) for item in (content.get("keywords") or []) if str(item).strip()]
    segments = split_visual_segments(content["script"], max_segments=8)
    custom_titles = content.get("visual_titles") or []
    palettes = [
        {"accent": (255, 209, 82), "side": (42, 32, 18), "tag": "AGENTIC WORK"},
        {"accent": (94, 234, 212), "side": (14, 42, 45), "tag": "SYSTEM FLOW"},
        {"accent": (129, 140, 248), "side": (28, 30, 64), "tag": "TOOL CALL"},
        {"accent": (244, 114, 182), "side": (55, 20, 42), "tag": "PROMPT OPS"},
        {"accent": (74, 222, 128), "side": (18, 48, 34), "tag": "TEAM SCALE"},
        {"accent": (251, 146, 60), "side": (58, 34, 18), "tag": "CONTENT PIPE"},
        {"accent": (248, 113, 113), "side": (58, 24, 28), "tag": "HUMAN CHECK"},
        {"accent": (56, 189, 248), "side": (18, 38, 58), "tag": "NEXT MOVE"},
    ]

    def text_size(draw, xy, text, font_obj, fill):
        draw.text(xy, text, font=font_obj, fill=fill)
        return draw.textbbox(xy, text, font=font_obj)

    def draw_tag(draw, xy, label, accent):
        x, y = xy
        draw.rounded_rectangle((x, y, x + 186, y + 42), radius=8, fill=(18, 24, 38), outline=(52, 65, 88), width=1)
        draw.rectangle((x, y, x + 7, y + 42), fill=accent)
        draw.text((x + 18, y + 10), label[:18].upper(), font=font(15), fill=(209, 213, 219))

    def draw_background(draw, accent, side):
        for y in range(height):
            t = y / height
            base = (
                int(8 + side[0] * t * 0.42),
                int(12 + side[1] * t * 0.38),
                int(22 + side[2] * t * 0.34),
            )
            draw.line((0, y, width, y), fill=base)
        draw.polygon([(0, 0), (82, 0), (0, 420)], fill=accent)
        draw.polygon([(width, 0), (width - 24, 0), (width, height)], fill=tuple(max(c // 5, 12) for c in accent))
        for offset in range(0, height, 180):
            draw.line((0, offset, width, offset + 360), fill=(18, 24, 38), width=1)

    def draw_footer(draw, accent):
        chips = keywords[:3] or ["AI", "Agent", "Workflow"]
        x = 64
        for chip in chips:
            chip_text = chip[:16]
            bbox = draw.textbbox((0, 0), chip_text, font=font(22))
            chip_w = bbox[2] - bbox[0] + 44
            draw.rounded_rectangle((x, 1734, x + chip_w, 1788), radius=8, fill=(18, 24, 38), outline=accent, width=2)
            draw.text((x + 22, 1748), chip_text, font=font(22), fill=(248, 250, 252))
            x += chip_w + 16

    def draw_card(draw, box, title, body, accent, kind):
        x1, y1, x2, y2 = box
        draw.rounded_rectangle(box, radius=8, fill=(14, 20, 34), outline=(54, 67, 92), width=2)
        draw.rectangle((x1, y1, x1 + 10, y2), fill=accent)
        draw.text((x1 + 34, y1 + 28), title, font=font(30), fill=accent)
        draw_wrapped(draw, (x1 + 34, y1 + 84), body, font(26), (226, 232, 240), 24, 12, max_lines=4)
        if kind == "flow":
            nodes = ["目标", "工具", "结果"]
            nx = x1 + 40
            ny = y2 - 128
            for i, node in enumerate(nodes):
                draw.rounded_rectangle((nx + i * 170, ny, nx + i * 170 + 112, ny + 52), radius=8, fill=(23, 31, 50), outline=accent, width=2)
                draw.text((nx + i * 170 + 31, ny + 12), node, font=font(22), fill=(248, 250, 252))
                if i < len(nodes) - 1:
                    draw.line((nx + i * 170 + 126, ny + 26, nx + i * 170 + 158, ny + 26), fill=accent, width=4)
                    draw.polygon([(nx + i * 170 + 158, ny + 26), (nx + i * 170 + 146, ny + 18), (nx + i * 170 + 146, ny + 34)], fill=accent)
        elif kind == "compare":
            left = (x1 + 34, y2 - 154, x1 + 310, y2 - 42)
            right = (x1 + 338, y2 - 154, x2 - 34, y2 - 42)
            draw.rounded_rectangle(left, radius=8, fill=(29, 37, 55), outline=(75, 85, 110), width=1)
            draw.rounded_rectangle(right, radius=8, fill=(24, 43, 48), outline=accent, width=2)
            draw.text((left[0] + 20, left[1] + 20), "过去", font=font(25), fill=(148, 163, 184))
            draw.text((right[0] + 20, right[1] + 20), "现在", font=font(25), fill=accent)
            draw.text((left[0] + 20, left[1] + 62), "聊天", font=font(28), fill=(226, 232, 240))
            draw.text((right[0] + 20, right[1] + 62), "执行", font=font(28), fill=(248, 250, 252))
        else:
            for i in range(5):
                bar_w = 120 + i * 64
                y = y2 - 154 + i * 24
                draw.rounded_rectangle((x1 + 34, y, x1 + 34 + bar_w, y + 12), radius=6, fill=accent if i == 4 else (55, 65, 85))

    def draw_metric_panel(draw, x, y, accent, label, value):
        draw.rounded_rectangle((x, y, x + 300, y + 132), radius=8, fill=(14, 20, 34), outline=(54, 67, 92), width=2)
        draw.text((x + 24, y + 22), label, font=font(22), fill=(148, 163, 184))
        draw.text((x + 24, y + 62), value, font=font(38), fill=accent)

    slide_data = []
    for index, segment in enumerate(segments):
        title = custom_titles[index] if len(custom_titles) == len(segments) else extract_visual_title(segment, content["video_title"], index)
        slide_data.append(
            {
                "label": f"{index + 1:02d}",
                "title": title,
                "body": shorten_visual_body(segment, max_chars=86),
                "kind": classify_visual_segment(segment, index),
                "numbers": extract_visual_numbers(segment),
            }
        )

    for index, item in enumerate(slide_data, start=1):
        palette = palettes[(index - 1) % len(palettes)]
        accent = palette["accent"]
        image = Image.new("RGB", (width, height), (8, 12, 22))
        draw = ImageDraw.Draw(image)
        draw_background(draw, accent, palette["side"])
        draw_tag(draw, (64, 92), palette["tag"], accent)
        draw.text((64, 154), f"{index:02d}", font=font(28), fill=accent)

        draw.line((64, 216, 1016, 216), fill=(*accent, 120), width=2)
        draw_wrapped(draw, (64, 252), item["body"], font(30), (203, 213, 225), 24, 12, max_lines=3)

        kind = item["kind"]
        if index == 1:
            draw_card(draw, (64, 500, 1016, 1058), "画面链路", "AI 从聊天窗口进入真实工作现场。", accent, "flow")
            draw_metric_panel(draw, 108, 1130, accent, "FORMAT", "9:16")
            draw_metric_panel(draw, 432, 1130, accent, "SCENES", str(len(slide_data)))
            draw_metric_panel(draw, 756, 1130, accent, "VOICE", "ASR")
        elif kind == "flow":
            draw_card(draw, (64, 500, 1016, 1060), "工作流", item["body"], accent, "flow")
            draw_card(draw, (64, 1120, 1016, 1450), "人机分工", "人负责判断方向，AI负责执行细节。", accent, "statement")
        elif kind == "compare":
            draw_card(draw, (64, 500, 1016, 1060), "Before / After", item["body"], accent, "compare")
            draw_metric_panel(draw, 64, 1130, accent, "OLD", "问答")
            draw_metric_panel(draw, 392, 1130, accent, "NEW", "系统")
        elif kind == "metric":
            nums = item["numbers"] or [f"{index}/{len(slide_data)}"]
            draw_card(draw, (64, 500, 1016, 950), "关键信号", item["body"], accent, "metric")
            for n, value in enumerate(nums[:3]):
                draw_metric_panel(draw, 64 + n * 324, 1025, accent, "SIGNAL", value)
        else:
            draw_card(draw, (64, 500, 1016, 1010), "核心判断", item["body"], accent, "statement")
            draw_card(draw, (64, 1070, 1016, 1400), "下一步", "把目标、工具、流程和验收标准连接起来。", accent, "flow")

        draw_footer(draw, accent)
        draw.text((64, 1832), "AI VIDEO SYSTEM", font=font(18), fill=(92, 108, 132))
        draw.text((830, 1832), f"{index:02d}/{len(slide_data):02d}", font=font(22), fill=accent)

        png_path = visual_dir / f"slide_{index:02d}.png"
        image.save(png_path, quality=95)
        pages.append(png_path)

    pdf_path = visual_dir / "visual_pages.pdf"
    pil_pages = [Image.open(path).convert("RGB") for path in pages]
    pil_pages[0].save(pdf_path, save_all=True, append_images=pil_pages[1:], resolution=144)
    for page in pil_pages:
        page.close()

    result = {
        "ok": True,
        "engine": "local-vertical-short-video",
        "outputDir": str(visual_dir),
        "pptxPath": None,
        "pdfPath": str(pdf_path),
        "pageImages": [str(path) for path in pages],
        "slideCount": len(pages),
    }
    write_json(task_dir / "ppt_result.json", result)
    return result


def generate_ppt(task_dir: Path, content: dict) -> dict:
    if VISUAL_ENGINE in {"local", "template", "offline"}:
        return generate_short_video_visual_pages(task_dir, content)
    if not NOTEBOOKLM_SERVER.exists():
        raise FileNotFoundError(f"NotebookLM PPT server script not found: {NOTEBOOKLM_SERVER}")
    spec = importlib.util.spec_from_file_location("notebooklm_ppt_server", NOTEBOOKLM_SERVER)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load NotebookLM PPT server module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ppt_root = task_dir / "ppt"
    payload = {
        "sourceText": content["script"],
        "description": content["ppt_brief"],
        "title": content["video_title"],
        "format": "presenter",
        "length": "default",
        "outputRoot": str(ppt_root),
    }
    result = module.generate_ppt(payload)
    result = ensure_widescreen_ppt_result(task_dir, result)
    write_json(task_dir / "ppt_result.json", result)
    return result


def pptx_size(path: Path) -> dict:
    from pptx import Presentation

    prs = Presentation(str(path))
    width = int(prs.slide_width)
    height = int(prs.slide_height)
    return {
        "width_emu": width,
        "height_emu": height,
        "width_inches": round(width / 914400, 3),
        "height_inches": round(height / 914400, 3),
        "ratio": round(width / height, 4) if height else 0,
        "slide_count": len(prs.slides),
    }


def convert_pptx_to_widescreen(source: Path, target: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    shutil.copy2(source, target)
    prs = Presentation(str(target))
    old_width = int(prs.slide_width)
    old_height = int(prs.slide_height)
    new_width = int(Inches(13.333333))
    new_height = int(Inches(7.5))
    scale = min(new_width / old_width, new_height / old_height)
    offset_x = int((new_width - old_width * scale) / 2)
    offset_y = int((new_height - old_height * scale) / 2)

    for slide in prs.slides:
        for shape in slide.shapes:
            try:
                shape.left = int(shape.left * scale) + offset_x
                shape.top = int(shape.top * scale) + offset_y
                shape.width = int(shape.width * scale)
                shape.height = int(shape.height * scale)
            except Exception:
                continue

    prs.slide_width = new_width
    prs.slide_height = new_height
    prs.save(str(target))
    return target


def ensure_widescreen_ppt_result(task_dir: Path, result: dict) -> dict:
    pptx_path_value = result.get("pptxPath")
    if not pptx_path_value:
        return result
    pptx_path = Path(pptx_path_value)
    if not pptx_path.exists():
        return result

    original_info = pptx_size(pptx_path)
    ratio = original_info["ratio"]
    validation = {
        "required_ratio": "16:9",
        "original": original_info,
        "converted": False,
        "status": "ok",
    }
    if abs(ratio - (16 / 9)) > 0.02:
        target = pptx_path.with_name(f"{pptx_path.stem}_16x9{pptx_path.suffix}")
        convert_pptx_to_widescreen(pptx_path, target)
        validation["converted"] = True
        validation["converted_path"] = str(target)
        validation["converted_info"] = pptx_size(target)
        result["originalPptxPath"] = str(pptx_path)
        result["pptxPath"] = str(target)
    result["pptxAspect"] = validation
    return result


def start_voicebox() -> None:
    try:
        status = http_json(f"{VOICEBOX_API}/status", timeout=3)
        if status.get("ok"):
            return
    except Exception:
        pass
    if not VOICEBOX_START.exists():
        raise FileNotFoundError(f"Voicebox start script not found: {VOICEBOX_START}")
    subprocess.run(
        ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(VOICEBOX_START), "-NoBrowser"],
        check=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )


def split_text(text: str, max_chars: int = 140) -> list[str]:
    tokens = re.split(r"([。！？!?；;\n])", text)
    pieces: list[str] = []
    buffer = ""
    for index in range(0, len(tokens), 2):
        token = tokens[index]
        punct = tokens[index + 1] if index + 1 < len(tokens) else ""
        sentence = token + punct
        if len(buffer + sentence) > max_chars and buffer.strip():
            pieces.append(buffer.strip())
            buffer = sentence
        else:
            buffer += sentence
        while len(buffer) > int(max_chars * 1.35):
            pieces.append(buffer[:max_chars].strip())
            buffer = buffer[max_chars:]
    if buffer.strip():
        pieces.append(buffer.strip())
    return pieces


def select_voice_profile(profile_name: str) -> dict:
    status = http_json(f"{VOICEBOX_API}/status", timeout=20)
    profiles = status.get("profiles") or []
    if not profile_name:
        selected_id = status.get("selected_profile_id")
        if selected_id:
            return status
        available = "?".join(str(item.get("name") or "").strip() for item in profiles if item.get("name"))
        raise RuntimeError(f"No Voicebox profile configured. Set ONE_CLICK_VOICE_PROFILE_NAME or select a cloned voice first. Available cloned voices: {available}")
    profile = next((item for item in profiles if str(item.get("name") or "").strip() == profile_name), None)
    if profile is None:
        available = "?".join(str(item.get("name") or "").strip() for item in profiles if item.get("name"))
        raise RuntimeError(f"Voicebox profile not found: {profile_name}. Available cloned voices: {available}")
    selected = http_json(f"{VOICEBOX_API}/select", {"profile_id": profile["id"]}, timeout=20)
    if not selected.get("ok"):
        raise RuntimeError(f"Failed to select Voicebox profile {profile_name}: {selected}")
    return {**status, "selected_profile_id": profile["id"], "selected_profile_name": profile.get("name")}

def generate_voice(task_dir: Path, content: dict, volume_gain: float, speed_factor: float, profile_name: str) -> dict:
    start_voicebox()
    status = select_voice_profile(profile_name)
    profile_id = status.get("selected_profile_id")
    if not profile_id:
        raise RuntimeError("Voicebox has no selected cloned voice. Open the Voicebox page and select or create one.")

    generation_ids: list[str] = []
    for part in split_text(content["voice_text"]):
        generation = http_json(
            f"{VOICEBOX_API}/generate",
            {
                "profile_id": profile_id,
                "text": part,
                "language": "zh",
                "engine": "qwen",
                "model_size": "0.6B",
                "seed": int(time.time()),
                "normalize": True,
                "max_chunk_chars": 140,
                "crossfade_ms": 50,
            },
            timeout=3600,
        )
        generation_id = str(generation.get("id") or "").strip()
        if not generation_id:
            raise RuntimeError(f"Voicebox did not return a generation id: {generation}")
        generation_ids.append(generation_id)
        for _ in range(2400):
            item = http_json(f"{VOICEBOX_API}/history/{generation_id}", timeout=30)
            if item.get("status") == "completed":
                break
            if item.get("status") in {"failed", "cancelled"}:
                raise RuntimeError(item.get("error") or item.get("status"))
            time.sleep(3)
        else:
            raise TimeoutError(f"Timed out waiting for Voicebox generation: {generation_id}")

    saved = http_json(
        f"{VOICEBOX_API}/concat-audio",
        {
            "generation_ids": generation_ids,
            "output_path": str(task_dir / "audio"),
            "filename": "narration.wav",
            "volume_gain": volume_gain,
            "speed_factor": speed_factor,
        },
        timeout=3600,
    )
    silence_repair = repair_long_silences(Path(saved["saved_path"]))
    if silence_repair.get("repaired"):
        saved["raw_saved_path"] = saved["saved_path"]
        saved["saved_path"] = silence_repair["output_path"]
    result = {
        "ok": True,
        "profile_id": profile_id,
        "profile_name": status.get("selected_profile_name"),
        "generation_ids": generation_ids,
        "silence_repair": silence_repair,
        **saved,
    }
    write_json(task_dir / "voice_result.json", result)
    return result


def audio_duration(path: Path) -> float:
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return float(completed.stdout.strip())


def detect_long_silences(path: Path, threshold_db: str = "-35dB", min_duration: float = 1.2) -> list[dict]:
    completed = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            f"silencedetect=noise={threshold_db}:d={min_duration}",
            "-f",
            "null",
            "-",
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    starts: list[float] = []
    silences: list[dict] = []
    for line in completed.stderr.splitlines():
        start_match = re.search(r"silence_start: ([0-9.]+)", line)
        if start_match:
            starts.append(float(start_match.group(1)))
        end_match = re.search(r"silence_end: ([0-9.]+).*silence_duration: ([0-9.]+)", line)
        if end_match and starts:
            start = starts.pop(0)
            end = float(end_match.group(1))
            duration = float(end_match.group(2))
            if duration >= min_duration:
                silences.append({"start": start, "end": end, "duration": duration})
    return silences


def repair_long_silences(path: Path, max_silence: float = 1.2, keep_silence: float = 0.35) -> dict:
    if not path.exists():
        return {"repaired": False, "reason": "audio not found", "path": str(path)}
    silences = detect_long_silences(path, min_duration=max_silence)
    if not silences:
        return {"repaired": False, "long_silences": [], "path": str(path)}

    duration = audio_duration(path)
    output = path.with_name(f"{path.stem}_repaired{path.suffix}")
    intervals: list[tuple[float, float]] = []
    last = 0.0
    for item in silences:
        start = float(item["start"])
        end = float(item["end"])
        intervals.append((last, min(start + keep_silence, end)))
        last = end
    intervals.append((last, duration))

    filter_parts: list[str] = []
    labels: list[str] = []
    for index, (start, end) in enumerate(intervals):
        if end - start <= 0.03:
            continue
        label = f"a{index}"
        labels.append(f"[{label}]")
        filter_parts.append(f"[0:a]atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS[{label}]")
    filter_parts.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-i",
            str(path),
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            str(output),
        ],
        check=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    remaining = detect_long_silences(output, min_duration=max_silence)
    return {
        "repaired": True,
        "input_path": str(path),
        "output_path": str(output),
        "long_silences": silences,
        "remaining_long_silences": remaining,
        "max_silence": max_silence,
        "kept_silence": keep_silence,
    }


def build_composer_input(
    task_dir: Path,
    output_root: Path,
    content: dict,
    ppt_result: dict | None,
    voice_result: dict | None,
) -> dict:
    payload = {
        "task_dir": str(task_dir),
        "output_root": str(output_root),
        "video_title": content["video_title"],
        "cover_title": content["cover_title"],
        "keywords": content["keywords"],
        "script_path": str(task_dir / "script.txt"),
        "xiaohongshu_note_path": str(task_dir / "xiaohongshu_note.txt"),
        "cover_image_path": content.get("cover_image_path") or None,
        "pptx_path": ppt_result.get("pptxPath") if ppt_result else None,
        "pdf_path": ppt_result.get("pdfPath") if ppt_result else None,
        "narration_wav_path": voice_result.get("saved_path") if voice_result else None,
        "use_composer_defaults": {
            "intro": True,
            "outro": True,
            "background_video": True,
            "background_music": True,
            "sound_effects": content.get("sound_effects_enabled", False),
        },
        "sound_effects_enabled": content.get("sound_effects_enabled", False),
        "sound_effects_volume": content.get(
            "sound_effects_volume",
            DEFAULT_SOUND_EFFECTS_VOLUME,
        ),
        "opening_sound_effect_path": content.get("opening_sound_effect_path") or None,
        "transition_sound_effect_path": content.get("transition_sound_effect_path") or None,
    }
    write_json(task_dir / "composer-input.json", payload)
    return payload


def copy_as(source: str | None, target: Path) -> Path | None:
    if not source:
        return None
    source_path = Path(source)
    if not source_path.exists():
        raise FileNotFoundError(f"Composer input asset not found: {source_path}")
    target = target.with_suffix(source_path.suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_path, target)
    return target


def copy_broll_videos(content: dict, input_dir: Path) -> list[dict]:
    broll_items = content.get("broll_videos") or []
    if not broll_items:
        return []
    broll_dir = input_dir / "broll_videos"
    broll_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, str] = {}
    copied: list[dict] = []
    for index, item in enumerate(broll_items, start=1):
        source = Path(str(item.get("path") or "").strip())
        if not source.exists():
            raise FileNotFoundError(f"B-roll video not found: {source}")
        target = broll_dir / f"broll_{index:02d}{source.suffix.lower()}"
        shutil.copy2(source, target)
        label = str(item.get("label") or source.stem).strip() or source.stem
        manifest[target.name] = label
        copied.append({"source": str(source), "target": str(target), "label": label})
    write_json(broll_dir / "manifest.json", manifest)
    return copied


def prepare_compose_video_job(task_dir: Path, output_root: Path, content: dict, ppt_result: dict | None, voice_result: dict | None) -> Path:
    job_dir = task_dir / "composer-job"
    input_dir = job_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)

    slide_path = None
    if ppt_result:
        slide_path = ppt_result.get("pptxPath") or ppt_result.get("pdfPath")
    copy_as(slide_path, input_dir / "ppt_file")
    copy_as(voice_result.get("saved_path") if voice_result else None, input_dir / "voiceover_audio")

    cover_image_path = content.get("cover_image_path") or content.get("coverImagePath")
    copy_as(str(cover_image_path).strip() if cover_image_path else None, input_dir / "cover_image")
    copy_as(content.get("opening_sound_effect_path"), input_dir / "opening_sfx")
    copy_as(content.get("transition_sound_effect_path"), input_dir / "transition_sfx")
    copied_broll = copy_broll_videos(content, input_dir)

    (input_dir / "script_text.txt").write_text(content["script"], encoding="utf-8")
    (input_dir / "title_text.txt").write_text(content["video_title"], encoding="utf-8")
    (input_dir / "title_keywords.txt").write_text("#".join(content["keywords"]), encoding="utf-8")
    (input_dir / "script_keywords.txt").write_text("#".join(content["keywords"]), encoding="utf-8")
    (input_dir / "output_dir.txt").write_text(str(output_root), encoding="utf-8")
    (input_dir / "sound_effects_enabled.txt").write_text(
        "1" if content.get("sound_effects_enabled", False) else "0",
        encoding="utf-8",
    )
    (input_dir / "sound_effects_volume.txt").write_text(
        str(content.get("sound_effects_volume", DEFAULT_SOUND_EFFECTS_VOLUME)),
        encoding="utf-8",
    )
    write_json(
        job_dir / "job-source.json",
        {
            "task_dir": str(task_dir),
            "slide_path": slide_path,
            "voiceover_audio": voice_result.get("saved_path") if voice_result else None,
            "output_root": str(output_root),
            "uses_fixed_assets": {
                "background_video": True,
                "bgm_audio": True,
                "intro_video": True,
                "outro_video": True,
                "sound_effects": content.get("sound_effects_enabled", False),
            },
            "custom_sound_effects": {
                "opening": content.get("opening_sound_effect_path") or None,
                "transition": content.get("transition_sound_effect_path") or None,
            },
            "broll_videos": copied_broll,
        },
    )
    return job_dir


def run_custom_composer(command: str, composer_input_path: Path, task_dir: Path) -> dict:
    completed = subprocess.run(
        f'{command} "{composer_input_path}"',
        shell=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(task_dir),
        timeout=7200,
    )
    result = {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
    write_json(task_dir / "composer_result.json", result)
    if completed.returncode != 0:
        raise RuntimeError(f"Composer failed with exit code {completed.returncode}. See composer_result.json.")
    return result


def run_compose_video(job_dir: Path, task_dir: Path) -> dict:
    if not VIDEO_COMPOSER_BUILD.exists():
        raise FileNotFoundError(f"compose-video build script not found: {VIDEO_COMPOSER_BUILD}")
    completed = subprocess.run(
        [sys.executable, str(VIDEO_COMPOSER_BUILD), "--job-dir", str(job_dir)],
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=7200,
    )
    result = {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "job_dir": str(job_dir),
    }
    if completed.returncode == 0 and completed.stdout.strip():
        try:
            result["manifest"] = json.loads(completed.stdout)
        except json.JSONDecodeError:
            pass
    write_json(task_dir / "composer_result.json", result)
    if completed.returncode != 0:
        raise RuntimeError(f"compose-video failed with exit code {completed.returncode}. See composer_result.json.")
    return result


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Run 文案 -> PPT + Voicebox -> viedo-auto-composer handoff.")
    parser.add_argument("--content-json", required=True, help="Path to structured 文案 + 配套 JSON.")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT), help="Output root. Defaults to D:\\短视频\\AI.")
    parser.add_argument("--skip-ppt", action="store_true", help="Skip NotebookLM PPT generation.")
    parser.add_argument("--skip-voice", action="store_true", help="Skip Voicebox narration generation.")
    parser.add_argument("--composer-cmd", default=os.environ.get("VIEDO_AUTO_COMPOSER_CMD", ""), help="Optional custom composer command. Defaults to local compose-video.")
    parser.add_argument("--skip-composer", action="store_true", help="Only prepare composer inputs; do not render final video.")
    parser.add_argument("--voice-profile-name", default=DEFAULT_VOICE_PROFILE_NAME, help="Voicebox cloned voice name to lock for narration.")
    parser.add_argument("--volume-gain", type=float, default=1.5)
    parser.add_argument("--speed-factor", type=float, default=None)
    parser.add_argument("--target-duration", type=int, default=None, help="Target video duration in seconds. Defaults to 45.")
    args = parser.parse_args()

    content = normalize_content(read_json(Path(args.content_json)))
    content = fit_content_to_duration(content, args.target_duration)
    speed_factor = args.speed_factor if args.speed_factor is not None else content["voice_speed"]
    output_root = Path(args.output_root)
    task_dir = create_task_dir(output_root, content)
    write_content_files(task_dir, content)

    status: dict = {"ok": False, "task_dir": str(task_dir), "steps": {}}
    ppt_result = None
    voice_result = None
    try:
        jobs = {}
        with ThreadPoolExecutor(max_workers=2) as executor:
            if not args.skip_ppt:
                jobs[executor.submit(generate_ppt, task_dir, content)] = "ppt"
            else:
                status["steps"]["ppt"] = {"ok": True, "skipped": True}

            if not args.skip_voice:
                jobs[executor.submit(generate_voice, task_dir, content, args.volume_gain, speed_factor, args.voice_profile_name)] = "voice"
            else:
                status["steps"]["voice"] = {"ok": True, "skipped": True}

            for future in as_completed(jobs):
                step = jobs[future]
                result = future.result()
                status["steps"][step] = {"ok": True, "result": result}
                if step == "ppt":
                    ppt_result = result
                elif step == "voice":
                    voice_result = result

        composer_input = build_composer_input(task_dir, output_root, content, ppt_result, voice_result)
        status["steps"]["composer_input"] = {"ok": True, "path": str(task_dir / "composer-input.json"), "result": composer_input}

        if args.skip_composer:
            job_dir = prepare_compose_video_job(task_dir, output_root, content, ppt_result, voice_result) if ppt_result and voice_result else None
            status["steps"]["composer"] = {
                "ok": True,
                "skipped": True,
                "job_dir": str(job_dir) if job_dir else None,
                "reason": "skip-composer was set.",
            }
        elif args.composer_cmd:
            composer_result = run_custom_composer(args.composer_cmd, task_dir / "composer-input.json", task_dir)
            status["steps"]["composer"] = composer_result
        else:
            job_dir = prepare_compose_video_job(task_dir, output_root, content, ppt_result, voice_result)
            composer_result = run_compose_video(job_dir, task_dir)
            status["steps"]["composer"] = composer_result

        status["ok"] = True
        return 0
    except Exception as exc:
        status["error"] = str(exc)
        return 1
    finally:
        write_json(task_dir / "run-status.json", status)
        print(json.dumps(status, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
