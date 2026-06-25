from __future__ import annotations

import argparse
import difflib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "runs"
FIXED_DIR = ROOT / "assets" / "fixed"
OUTPUT_DIR = ROOT / "outputs"
MAIN_FRAME_WIDTH = 1080
MAIN_FRAME_HEIGHT = 1920
MAIN_FRAME_Y = 0
INTRO_OUTRO_WIDTH = MAIN_FRAME_WIDTH
INTRO_OUTRO_HEIGHT = MAIN_FRAME_HEIGHT
VOICE_LOUDNORM_I = -16
VOICE_LOUDNORM_TP = -1.5
VOICE_LOUDNORM_LRA = 8
BGM_LOUDNORM_I = -24
BGM_LOUDNORM_TP = -4
BGM_LOUDNORM_LRA = 18
FINAL_LOUDNORM_I = -15
FINAL_LOUDNORM_TP = -1.5
FINAL_LOUDNORM_LRA = 9
FIXED_VOICE_VOLUME = 150
FIXED_BGM_VOLUME = 45
DEFAULT_SFX_VOLUME = 45
MIN_AUDIO_VOLUME = 0
MAX_AUDIO_VOLUME = 150
COVER_HOLD_DURATION = 0.5
SEGMENT_XFADE = 0.35
BROLL_FIELD_NAME = "broll_videos"
BROLL_MATCH_THRESHOLD = 0.08
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}


def read_env_int(name: str, default: int, minimum: int | None = None) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        value = default
    return max(value, minimum) if minimum is not None else value


def read_env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


VOICE_ASR_MODEL = os.environ.get("VAC_WHISPER_MODEL", "base").strip() or "base"
VOICE_ASR_DEVICE = os.environ.get("VAC_WHISPER_DEVICE", "cpu").strip() or "cpu"
VOICE_ASR_COMPUTE_TYPE = os.environ.get("VAC_WHISPER_COMPUTE_TYPE", "int8").strip() or "int8"
VOICE_ASR_BEAM_SIZE = read_env_int("VAC_WHISPER_BEAM_SIZE", 3, minimum=1)
VOICE_ALIGNMENT_MIN_MATCH_RATIO = read_env_float("VAC_ALIGNMENT_MIN_MATCH_RATIO", 0.22)
VOICE_ASR_CACHE: dict[tuple[str, int, str], tuple[list[tuple[float, float, str]], list[tuple[float, float]], str]] = {}
VOICE_ASR_SEGMENT_CACHE: dict[tuple[str, int, str], tuple[list[tuple[float, float, str]], str]] = {}


class BuildError(RuntimeError):
    pass


@dataclass
class BrollSegment:
    path: Path
    start: float
    end: float
    text: str
    terms: set[str]

    @property
    def duration(self) -> float:
        return max(self.end - self.start, 0.2)


def run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        cmd,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and completed.returncode != 0:
        raise BuildError(
            f"Command failed: {' '.join(cmd)}\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
        )
    return completed


def ffprobe_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    result = run(cmd)
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise BuildError(f"Unable to read duration for {path}") from exc


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(min(value, maximum), minimum)


def read_audio_volume_setting(inputs_dir: Path, name: str, default: int) -> int:
    path = inputs_dir / f"{name}.txt"
    if not path.exists():
        return default
    try:
        return int(round(float(path.read_text(encoding="utf-8").lstrip("\ufeff").strip())))
    except ValueError:
        return default


def read_bool_setting(inputs_dir: Path, name: str, default: bool) -> bool:
    path = inputs_dir / f"{name}.txt"
    if not path.exists():
        return default
    value = path.read_text(encoding="utf-8").lstrip("\ufeff").strip().lower()
    if not value:
        return default
    return value not in {"0", "false", "no", "off", "disabled"}


def volume_to_loudnorm_i(volume: int, base_i: float) -> float:
    safe_volume = clamp(volume, MIN_AUDIO_VOLUME, MAX_AUDIO_VOLUME)
    if safe_volume <= 0:
        return -70.0
    # The UI is percent-like: 100 keeps the base target, each 10 points is about 1 dB.
    return round(base_i + ((safe_volume - 100) / 10), 1)


def build_sound_effect_track(
    opening_path: Path | None,
    transition_path: Path | None,
    events: list[dict],
    total_duration: float,
    volume: int,
    output_path: Path,
) -> Path | None:
    if not events or volume <= 0:
        return None
    input_args: list[str] = []
    filter_parts: list[str] = []
    labels: list[str] = []
    # Integrated loudness normalization is unstable for sub-second effects and
    # can turn a quiet transition into a near-full-scale broadband spike.
    gain = clamp(volume / 18.0, 0.0, 4.0)

    for index, event in enumerate(events):
        source = opening_path if event["type"] == "opening" else transition_path
        if source is None or not source.exists():
            continue
        event_time = clamp(float(event["time"]), 0.0, max(total_duration - 0.05, 0.0))
        max_effect_duration = 3.0 if event["type"] == "opening" else 1.5
        effect_duration = min(
            ffprobe_duration(source),
            max_effect_duration,
            max(total_duration - event_time, 0.05),
        )
        fade_in_duration = min(0.015, effect_duration / 4)
        fade_out_duration = min(0.08, effect_duration / 3)
        fade_out_start = max(effect_duration - fade_out_duration, fade_in_duration)
        delay_ms = int(round(event_time * 1000))
        input_args.extend(["-i", str(source)])
        input_index = len(input_args) // 2 - 1
        label = f"[sfx_event_{len(labels)}]"
        filter_parts.append(
            f"[{input_index}:a]atrim=0:{effect_duration:.3f},asetpts=PTS-STARTPTS,"
            "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            "highpass=f=70,lowpass=f=12000,"
            f"afade=t=in:st=0:d={fade_in_duration:.3f},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_duration:.3f},"
            f"volume={gain:.3f},alimiter=limit=0.50:level=false,"
            f"adelay={delay_ms}|{delay_ms}{label}"
        )
        labels.append(label)

    if not labels:
        return None
    filter_parts.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,"
        f"apad=pad_dur={total_duration:.3f},atrim=0:{total_duration:.3f},"
        "alimiter=limit=0.60:level=false[sfx_out]"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            "ffmpeg",
            "-y",
            *input_args,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[sfx_out]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(output_path),
        ]
    )
    return output_path


def export_ppt_slides(ppt_path: Path, output_dir: Path) -> list[Path]:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    export_dir = str(output_dir)
    ppt_file = str(ppt_path)
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$lastError = $null
for ($attempt = 1; $attempt -le 3; $attempt++) {{
  $ppt = $null
  $presentation = $null
  try {{
    $ppt = New-Object -ComObject PowerPoint.Application
    $ppt.Visible = -1
    $presentation = $ppt.Presentations.Open('{ppt_file.replace("'", "''")}', $true, $false, $false)
    $presentation.Export('{export_dir.replace("'", "''")}', 'PNG')
    break
  }} catch {{
    $lastError = $_
    Get-Process POWERPNT -ErrorAction SilentlyContinue |
      Where-Object {{ [string]::IsNullOrWhiteSpace($_.MainWindowTitle) }} |
      Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    if ($attempt -eq 3) {{ throw $lastError }}
  }} finally {{
    if ($presentation -ne $null) {{
      $presentation.Close()
      [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($presentation)
    }}
    if ($ppt -ne $null) {{
      $ppt.Quit()
      [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($ppt)
    }}
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
  }}
}}
"""
    run(["powershell", "-NoProfile", "-Command", ps_script])
    slides = sorted(output_dir.glob("Slide*.PNG"), key=natural_sort_key)
    if not slides:
        slides = sorted(output_dir.glob("*.png"), key=natural_sort_key)
    if not slides:
        raise BuildError("PowerPoint export succeeded but no slide images were found.")
    return slides


def export_pdf_pages(pdf_path: Path, output_dir: Path) -> list[Path]:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        import fitz
    except ImportError as exc:
        raise BuildError("PDF rendering requires PyMuPDF. Run: python -m pip install PyMuPDF") from exc

    doc = fitz.open(str(pdf_path))
    try:
        if doc.page_count == 0:
            raise BuildError("PDF has no pages.")
        zoom = 2.0
        matrix = fitz.Matrix(zoom, zoom)
        pages: list[Path] = []
        for index in range(doc.page_count):
            page = doc.load_page(index)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            target = output_dir / f"page_{index + 1:04d}.png"
            pix.save(str(target))
            pages.append(target)
        return pages
    finally:
        doc.close()


def export_document_pages(document_path: Path, output_dir: Path) -> list[Path]:
    suffix = document_path.suffix.lower()
    if suffix == ".pdf":
        return export_pdf_pages(document_path, output_dir)
    if suffix in {".ppt", ".pptx"}:
        return export_ppt_slides(document_path, output_dir)
    raise BuildError(f"Unsupported slide document format: {document_path.suffix}")


def natural_sort_key(path: Path):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def clean_text_for_weight(text: str) -> str:
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def segment_script(script_text: str, slide_count: int) -> list[str]:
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

    sentences = split_subtitle_blocks(script_text)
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


def split_subtitle_blocks(script_text: str) -> list[str]:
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


def merge_short_subtitle_blocks(
    blocks: list[str],
    min_chars: int = 8,
    max_chars: int = 22,
) -> list[str]:
    merged: list[str] = []
    buffer = ""

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        candidate = f"{buffer}{block}"
        if buffer and len(clean_text_for_weight(candidate)) > max_chars:
            merged.append(buffer)
            buffer = block
        else:
            buffer = candidate

        if (
            len(clean_text_for_weight(buffer)) >= min_chars
            and re.search(r"[\u3002\uff01\uff1f!?；;]$", buffer)
        ):
            merged.append(buffer)
            buffer = ""

    if buffer:
        if (
            merged
            and len(clean_text_for_weight(buffer)) < min_chars
            and len(clean_text_for_weight(f"{merged[-1]}{buffer}")) <= max_chars
        ):
            merged[-1] = f"{merged[-1]}{buffer}"
        else:
            merged.append(buffer)

    return merged


def split_script_to_count(script_text: str, count: int) -> list[str]:
    cleaned = re.sub(r"\s+", "", script_text).strip()
    if count <= 0 or not cleaned:
        return []
    if count == 1:
        return [cleaned]

    preferred_breaks = set("。！？!?；;，,、")
    chunks: list[str] = []
    start = 0
    for index in range(count - 1):
        remaining_chunks = count - index
        remaining_chars = len(cleaned) - start
        if remaining_chars <= remaining_chunks:
            break
        target = start + max(1, round(remaining_chars / remaining_chunks))
        lower = max(start + 1, target - 8)
        upper = min(len(cleaned) - (remaining_chunks - 1), target + 8)
        split_at = None
        for pos in range(upper, lower - 1, -1):
            if cleaned[pos - 1] in preferred_breaks:
                split_at = pos
                break
        if split_at is None:
            split_at = upper
        chunks.append(cleaned[start:split_at])
        start = split_at
    chunks.append(cleaned[start:])

    while len(chunks) < count:
        longest_index = max(range(len(chunks)), key=lambda item: len(chunks[item]))
        longest = chunks.pop(longest_index)
        middle = max(1, len(longest) // 2)
        chunks.insert(longest_index, longest[middle:])
        chunks.insert(longest_index, longest[:middle])
    return chunks[:count]


def group_asr_timings_to_script_blocks(
    asr_subtitles: list[tuple[float, float, str]],
    script_blocks: list[str],
) -> list[tuple[float, float, str]]:
    if not asr_subtitles or not script_blocks:
        return []
    total_weight = sum(max(len(clean_text_for_weight(block)), 1) for block in script_blocks)
    entries: list[tuple[float, float, str]] = []
    cursor = 0
    for index, block in enumerate(script_blocks):
        weight_before = sum(max(len(clean_text_for_weight(item)), 1) for item in script_blocks[:index])
        weight_after = weight_before + max(len(clean_text_for_weight(block)), 1)
        start_index = cursor
        end_index = round(weight_after / total_weight * len(asr_subtitles))
        remaining_blocks = len(script_blocks) - index - 1
        end_index = max(start_index + 1, end_index)
        end_index = min(end_index, len(asr_subtitles) - remaining_blocks)
        if index == len(script_blocks) - 1:
            end_index = len(asr_subtitles)
        selected = asr_subtitles[start_index:end_index]
        if selected:
            entries.append((selected[0][0], selected[-1][1], block))
        cursor = end_index
    return entries


def merge_too_short_subtitle_entries(
    entries: list[tuple[float, float, str]],
    min_duration: float = 1.0,
) -> list[tuple[float, float, str]]:
    merged: list[tuple[float, float, str]] = []
    for start, end, text in entries:
        if merged and end - start < min_duration:
            prev_start, _prev_end, prev_text = merged[-1]
            merged[-1] = (prev_start, end, f"{prev_text}{text}")
        else:
            merged.append((start, end, text))
    if len(merged) >= 2 and merged[-1][1] - merged[-1][0] < min_duration:
        last_start, last_end, last_text = merged.pop()
        prev_start, _prev_end, prev_text = merged[-1]
        merged[-1] = (prev_start, last_end, f"{prev_text}{last_text}")
    return merged


def wrap_title_text(text: str, max_chars_per_line: int = 14, max_lines: int | None = None) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return ""

    tokens: list[str] = []
    raw_tokens = re.findall(r"[A-Za-z0-9%+._-]+|[\u4e00-\u9fff]|[^\s]", cleaned)
    for token in raw_tokens:
        if re.fullmatch(r"[A-Za-z0-9%+._-]+", token) and len(token) > max_chars_per_line:
            tokens.extend(token[index : index + max_chars_per_line] for index in range(0, len(token), max_chars_per_line))
        else:
            tokens.append(token)

    lines: list[str] = []
    current = ""
    for token in tokens:
        separator = " " if current and re.match(r"[A-Za-z0-9%+._-]+$", token) and re.search(r"[A-Za-z0-9%+._-]$", current) else ""
        candidate = f"{current}{separator}{token}"
        if current and len(re.sub(r"\s+", "", candidate)) > max_chars_per_line:
            lines.append(current.strip())
            current = token
        else:
            current = candidate

    if current.strip():
        lines.append(current.strip())
    if max_lines and len(lines) > max_lines:
        head = lines[: max_lines - 1]
        tail = "".join(line.strip() for line in lines[max_lines - 1 :]).strip()
        lines = [*head, tail] if tail else head
    return "\n".join(lines)


def title_style_for_text(title_text: str) -> tuple[int, int, str]:
    wrapped = wrap_title_text(title_text, max_chars_per_line=14, max_lines=2)
    line_count = max(wrapped.count("\n") + 1, 1) if wrapped else 1
    longest = max((len(clean_text_for_weight(line)) for line in wrapped.splitlines()), default=0)
    font_size = 82 if line_count == 1 else 74
    if longest > 18:
        font_size = min(font_size, 68)
    if longest > 24:
        font_size = min(font_size, 62)
    # Keep the title safely above MAIN_FRAME_Y even when it wraps to two lines.
    margin_v = 520 if line_count == 1 else 500
    return font_size, margin_v, wrapped


def trim_caption_line(text: str, max_chars: int) -> str:
    cleaned = text.strip()
    if len(clean_text_for_weight(cleaned)) <= max_chars:
        return cleaned
    result = ""
    for token in re.findall(r"[A-Za-z0-9%+._-]+|[\u4e00-\u9fff]|[^\s]", cleaned):
        separator = " " if result and re.match(r"[A-Za-z0-9%+._-]+$", token) and re.search(r"[A-Za-z0-9%+._-]$", result) else ""
        candidate = f"{result}{separator}{token}"
        if len(clean_text_for_weight(candidate)) >= max_chars:
            remaining = max(max_chars - len(clean_text_for_weight(result)) - 1, 0)
            if remaining > 0:
                result = f"{result}{separator}{token[:remaining]}"
            break
        result = candidate
    return result.strip()


def wrap_caption_text(text: str, max_chars: int = 14) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(clean_text_for_weight(cleaned)) <= max_chars:
        return cleaned

    lines: list[str] = []
    current = ""
    tokens: list[str] = []
    for token in re.findall(r"[A-Za-z0-9%+._-]+|[\u4e00-\u9fff]|[^\s]", cleaned):
        if re.fullmatch(r"[A-Za-z0-9%+._-]+", token) and len(token) > max_chars:
            tokens.extend(token[index : index + max_chars] for index in range(0, len(token), max_chars))
        else:
            tokens.append(token)
    for token in tokens:
        separator = " " if current and re.match(r"[A-Za-z0-9%+._-]+$", token) and re.search(r"[A-Za-z0-9%+._-]$", current) else ""
        candidate = f"{current}{separator}{token}"
        if current and len(clean_text_for_weight(candidate)) > max_chars:
            lines.append(current.strip())
            current = token
        else:
            current = candidate
    if current.strip():
        lines.append(current.strip())
    return "\n".join(lines)


def allocate_durations(script_segments: list[str], total_duration: float) -> list[float]:
    if total_duration <= 0:
        return [0.2 for _ in script_segments]

    min_per_slide = min(1.0, total_duration / max(len(script_segments), 1))
    cleaned_weights = [max(len(clean_text_for_weight(text)), 1) for text in script_segments]
    minimum_total = min_per_slide * len(script_segments)

    if minimum_total >= total_duration:
        even = total_duration / len(script_segments)
        return [even for _ in script_segments]

    extra_budget = total_duration - minimum_total
    weight_sum = sum(cleaned_weights) or len(script_segments)
    durations = []
    for weight in cleaned_weights:
        durations.append(min_per_slide + extra_budget * (weight / weight_sum))

    drift = total_duration - sum(durations)
    durations[-1] += drift
    return durations


def fit_durations_to_total(durations: list[float], total_duration: float, min_duration: float = 0.2) -> list[float]:
    if not durations:
        return []
    if total_duration <= 0:
        return [min_duration for _ in durations]
    if total_duration <= min_duration * len(durations):
        return [total_duration / len(durations) for _ in durations]

    weights = [max(duration, 0.0) for duration in durations]
    weight_sum = sum(weights)
    if weight_sum <= 0:
        weights = [1.0 for _ in durations]
        weight_sum = sum(weights)

    extra = total_duration - min_duration * len(durations)
    fitted = [min_duration + extra * (weight / weight_sum) for weight in weights]
    fitted[-1] += total_duration - sum(fitted)
    return fitted


def alignment_chars(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]|[\u4e00-\u9fff]", text.lower())


def voice_asr_model_candidates() -> list[str]:
    candidates = [VOICE_ASR_MODEL]
    if VOICE_ASR_MODEL != "base":
        candidates.append("base")
    return candidates


def transcribe_voiceover_words(
    voiceover_path: Path,
    initial_prompt: str,
) -> tuple[list[tuple[float, float, str]], list[tuple[float, float]], str]:
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        raise BuildError("faster_whisper is not available") from exc

    stat = voiceover_path.stat()
    cache_key = (str(voiceover_path.resolve()), stat.st_mtime_ns, VOICE_ASR_MODEL)
    if cache_key in VOICE_ASR_CACHE:
        return VOICE_ASR_CACHE[cache_key]

    prompt = initial_prompt.strip()[:1800] or None
    last_error: Exception | None = None
    for model_name in voice_asr_model_candidates():
        try:
            model = WhisperModel(model_name, device=VOICE_ASR_DEVICE, compute_type=VOICE_ASR_COMPUTE_TYPE)
            segments, _ = model.transcribe(
                str(voiceover_path),
                language="zh",
                vad_filter=False,
                word_timestamps=True,
                beam_size=VOICE_ASR_BEAM_SIZE,
                temperature=0.0,
                condition_on_previous_text=True,
                initial_prompt=prompt,
            )
            word_times: list[tuple[float, float, str]] = []
            segment_times: list[tuple[float, float]] = []
            for segment in segments:
                segment_times.append((float(segment.start), float(segment.end)))
                for word in segment.words or []:
                    token = (word.word or "").strip()
                    if token:
                        word_times.append((float(word.start), float(word.end), token))
            result = (word_times, segment_times, model_name)
            VOICE_ASR_CACHE[cache_key] = result
            return result
        except Exception as exc:
            last_error = exc

    raise BuildError(f"Voiceover ASR failed: {last_error}")


def split_asr_subtitle_segment(start: float, end: float, text: str, max_chars: int = 22) -> list[tuple[float, float, str]]:
    cleaned = re.sub(r"\s+", "", text).strip()
    if not cleaned:
        return []
    parts = [item for item in re.split(r"(?<=[。！？!?；;，,、])", cleaned) if item]
    if not parts:
        parts = [cleaned]
    expanded: list[str] = []
    for part in parts:
        if len(part) <= max_chars:
            expanded.append(part)
            continue
        for index in range(0, len(part), max_chars):
            expanded.append(part[index : index + max_chars])
    total_units = sum(max(len(alignment_chars(part)), 1) for part in expanded)
    cursor = start
    result: list[tuple[float, float, str]] = []
    span = max(end - start, 0.2)
    for index, part in enumerate(expanded):
        units = max(len(alignment_chars(part)), 1)
        part_end = end if index == len(expanded) - 1 else start + span * (sum(max(len(alignment_chars(p)), 1) for p in expanded[: index + 1]) / total_units)
        if part_end - cursor < 0.35 and index != len(expanded) - 1:
            continue
        result.append((cursor, max(part_end, cursor + 0.25), part))
        cursor = part_end
    return result


def transcribe_voiceover_subtitles(
    voiceover_path: Path,
    initial_prompt: str,
    total_duration: float,
) -> tuple[list[tuple[float, float, str]], str]:
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        raise BuildError("faster_whisper is not available") from exc

    stat = voiceover_path.stat()
    cache_key = (str(voiceover_path.resolve()), stat.st_mtime_ns, VOICE_ASR_MODEL)
    if cache_key in VOICE_ASR_SEGMENT_CACHE:
        return VOICE_ASR_SEGMENT_CACHE[cache_key]

    prompt = initial_prompt.strip()[:1800] or None
    last_error: Exception | None = None
    for model_name in voice_asr_model_candidates():
        try:
            model = WhisperModel(model_name, device=VOICE_ASR_DEVICE, compute_type=VOICE_ASR_COMPUTE_TYPE)
            raw_segments, _ = model.transcribe(
                str(voiceover_path),
                language="zh",
                vad_filter=False,
                word_timestamps=False,
                beam_size=VOICE_ASR_BEAM_SIZE,
                temperature=0.0,
                condition_on_previous_text=True,
                initial_prompt=prompt,
            )
            subtitle_segments: list[tuple[float, float, str]] = []
            for segment in raw_segments:
                text = (segment.text or "").strip()
                start = clamp(float(segment.start), 0.0, total_duration)
                end = min(max(float(segment.end), start + 0.2), total_duration)
                subtitle_segments.extend(split_asr_subtitle_segment(start, end, text))
            if subtitle_segments:
                result = (subtitle_segments, model_name)
                VOICE_ASR_SEGMENT_CACHE[cache_key] = result
                return result
        except Exception as exc:
            last_error = exc

    raise BuildError(f"Voiceover subtitle ASR failed: {last_error}")


def build_asr_char_timeline(
    word_times: list[tuple[float, float, str]],
    total_duration: float,
) -> tuple[list[str], list[tuple[float, float]]]:
    chars: list[str] = []
    char_times: list[tuple[float, float]] = []
    for start, end, token in word_times:
        token_chars = alignment_chars(token)
        if not token_chars:
            continue
        safe_start = clamp(start, 0.0, total_duration)
        safe_end = clamp(max(end, start + 0.02), safe_start, total_duration)
        span = max(safe_end - safe_start, 0.02)
        for index, char in enumerate(token_chars):
            char_start = safe_start + span * index / len(token_chars)
            char_end = safe_start + span * (index + 1) / len(token_chars)
            chars.append(char)
            char_times.append((clamp(char_start, 0.0, total_duration), clamp(char_end, 0.0, total_duration)))
    return chars, char_times


def weighted_word_boundaries(
    chunks: list[str],
    word_times: list[tuple[float, float, str]],
    total_duration: float,
) -> list[float]:
    weights = [max(len(clean_text_for_weight(chunk)), 1) for chunk in chunks]
    total_weight = sum(weights)
    boundaries = [0.0]
    cursor = 0
    total_words = len(word_times)
    for weight in weights[:-1]:
        cursor += weight
        target_word = max(min(round(cursor / total_weight * total_words), total_words - 1), 0)
        boundaries.append(word_times[target_word][0] if word_times else total_duration * cursor / total_weight)
    boundaries.append(total_duration)
    return boundaries


def align_chunks_to_asr_boundaries(
    chunks: list[str],
    word_times: list[tuple[float, float, str]],
    total_duration: float,
) -> tuple[list[float] | None, float]:
    script_chars: list[str] = []
    chunk_lengths: list[int] = []
    for chunk in chunks:
        chars = alignment_chars(chunk)
        chunk_lengths.append(len(chars))
        script_chars.extend(chars)

    asr_chars, asr_char_times = build_asr_char_timeline(word_times, total_duration)
    if not script_chars or not asr_chars:
        return None, 0.0

    matcher = difflib.SequenceMatcher(None, script_chars, asr_chars, autojunk=False)
    script_to_asr: dict[int, int] = {}
    for tag, script_start, script_end, asr_start, _asr_end in matcher.get_opcodes():
        if tag != "equal":
            continue
        for offset in range(script_end - script_start):
            script_to_asr[script_start + offset] = asr_start + offset

    match_ratio = len(script_to_asr) / max(len(script_chars), 1)
    if match_ratio < VOICE_ALIGNMENT_MIN_MATCH_RATIO:
        return None, match_ratio

    mapped_positions = sorted(script_to_asr)

    def time_for_script_position(position: int) -> float:
        if position <= 0:
            return 0.0
        if position >= len(script_chars):
            return total_duration
        if position in script_to_asr:
            return asr_char_times[script_to_asr[position]][0]
        if position - 1 in script_to_asr:
            return asr_char_times[script_to_asr[position - 1]][1]

        left_candidates = [item for item in mapped_positions if item < position]
        right_candidates = [item for item in mapped_positions if item > position]
        left = left_candidates[-1] if left_candidates else None
        right = right_candidates[0] if right_candidates else None
        if left is not None and right is not None and right > left:
            left_time = asr_char_times[script_to_asr[left]][1]
            right_time = asr_char_times[script_to_asr[right]][0]
            ratio = (position - left) / (right - left)
            return left_time + (right_time - left_time) * ratio
        if left is not None:
            return asr_char_times[script_to_asr[left]][1]
        if right is not None:
            return asr_char_times[script_to_asr[right]][0]
        return total_duration * position / max(len(script_chars), 1)

    min_gap = min(0.12, total_duration / max(len(chunks), 1) * 0.25)
    boundaries = [0.0]
    cursor = 0
    for index, length in enumerate(chunk_lengths[:-1]):
        cursor += length
        raw_time = time_for_script_position(cursor)
        remaining = len(chunks) - index - 1
        upper = max(total_duration - min_gap * remaining, boundaries[-1] + min_gap)
        boundaries.append(clamp(raw_time, boundaries[-1] + min_gap, upper))
    boundaries.append(total_duration)
    return boundaries, match_ratio


def get_audio_aligned_boundaries(
    voiceover_path: Path,
    chunks: list[str],
    total_duration: float,
) -> tuple[list[float], str]:
    if not chunks:
        return [0.0], "no_chunks"
    try:
        word_times, segment_times, model_name = transcribe_voiceover_words(voiceover_path, " ".join(chunks))
    except BuildError as exc:
        durations = allocate_durations(chunks, total_duration)
        reason = "fallback_no_faster_whisper" if "faster_whisper" in str(exc) else "fallback_asr_failed"
        return durations_to_boundaries(durations), reason

    if not word_times and not segment_times:
        durations = allocate_durations(chunks, total_duration)
        return durations_to_boundaries(durations), "fallback_empty_asr"

    boundaries, match_ratio = align_chunks_to_asr_boundaries(chunks, word_times, total_duration)
    if boundaries:
        durations = [
            max(boundaries[index + 1] - boundaries[index], 0.0)
            for index in range(len(boundaries) - 1)
        ]
        average_duration = total_duration / max(len(chunks), 1)
        minimum_readable = min(0.8, average_duration * 0.35)
        if durations and min(durations) < minimum_readable:
            return (
                weighted_word_boundaries(chunks, word_times, total_duration),
                f"asr_word_timestamps_{model_name}_{match_ratio:.2f}_stabilized",
            )
        return boundaries, f"asr_text_match_{model_name}_{match_ratio:.2f}"
    return weighted_word_boundaries(chunks, word_times, total_duration), f"asr_word_timestamps_{model_name}_{match_ratio:.2f}"


def durations_to_boundaries(durations: list[float]) -> list[float]:
    boundaries = [0.0]
    current = 0.0
    for duration in durations:
        current += duration
        boundaries.append(current)
    return boundaries


def boundaries_to_durations(boundaries: list[float], total_duration: float) -> list[float]:
    durations: list[float] = []
    for index in range(len(boundaries) - 1):
        start = min(max(boundaries[index], 0.0), total_duration)
        end = min(max(boundaries[index + 1], start + 0.1), total_duration)
        durations.append(max(end - start, 0.1))
    drift = total_duration - sum(durations)
    durations[-1] += drift
    return durations


def get_audio_aligned_sentence_durations(
    voiceover_path: Path,
    sentences: list[str],
    total_duration: float,
) -> tuple[list[float], str]:
    boundaries, timing_mode = get_audio_aligned_boundaries(voiceover_path, sentences, total_duration)
    durations = boundaries_to_durations(boundaries, total_duration)
    average_duration = total_duration / max(len(sentences), 1)
    minimum_readable = min(1.0, average_duration * 0.4)
    return (
        fit_durations_to_total(
            durations,
            total_duration,
            min_duration=minimum_readable,
        ),
        timing_mode,
    )


def get_audio_aligned_window_durations(
    voiceover_path: Path,
    chunks: list[str],
    source_duration: float,
    target_duration: float,
    window_start: float,
    window_end: float,
) -> tuple[list[float], str]:
    boundaries, timing_mode = get_audio_aligned_boundaries(voiceover_path, chunks, source_duration)
    overlaps: list[float] = []
    for index in range(len(chunks)):
        start = max(boundaries[index], window_start)
        end = min(boundaries[index + 1], window_end)
        overlaps.append(max(end - start, 0.0))
    average_duration = target_duration / max(len(chunks), 1)
    min_slide_duration = min(1.5, average_duration * 0.5)
    fitted = fit_durations_to_total(
        overlaps,
        target_duration,
        min_duration=min_slide_duration,
    )
    if len(fitted) >= 4 and max(fitted) > average_duration * 1.8:
        return (
            allocate_durations(chunks, target_duration),
            f"{timing_mode}_fallback_balanced",
        )
    return (fitted, timing_mode)


def format_ass_time(seconds: float) -> str:
    total_cs = max(int(round(seconds * 100)), 0)
    hours = total_cs // 360000
    remainder = total_cs % 360000
    minutes = remainder // 6000
    remainder %= 6000
    secs = remainder // 100
    centis = remainder % 100
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def escape_ass_text(text: str) -> str:
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r", "")
        .replace("\n", r"\N")
    )


def write_ass_subtitles(
    title_text: str,
    script_text: str,
    voiceover_path: Path,
    total_duration: float,
    output_path: Path,
    time_offset: float = 0.0,
) -> tuple[int, str]:
    try:
        asr_subtitles, model_name = transcribe_voiceover_subtitles(voiceover_path, script_text, total_duration)
        script_blocks = merge_short_subtitle_blocks(split_subtitle_blocks(script_text))
        subtitle_entries = merge_too_short_subtitle_entries(
            group_asr_timings_to_script_blocks(asr_subtitles, script_blocks)
        )
        timing_mode = f"asr_segment_timing_script_text_{model_name}"
    except BuildError:
        subtitle_blocks = merge_short_subtitle_blocks(split_subtitle_blocks(script_text))
        durations, timing_mode = get_audio_aligned_sentence_durations(voiceover_path, subtitle_blocks, total_duration)
        subtitle_entries = []
        current = 0.0
        for index, block in enumerate(subtitle_blocks):
            duration = durations[index]
            start = current
            end = total_duration if index == len(subtitle_blocks) - 1 else min(current + duration, total_duration)
            current = end
            subtitle_entries.append((start, end, block))
    subtitle_font = "Noto Sans SC Medium"
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "",
        "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
        f"Style: Subtitle,{subtitle_font},54,&H00FFFFFF,&H000000FF,&H00101010,&H88000000,0,0,0,0,104,100,0,0,1,4,2,2,70,70,470,1",
        "",
        "[Events]",
        "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text",
    ]

    for start, end, block in subtitle_entries:
        lines.append(
            f"Dialogue: 0,{format_ass_time(start + time_offset)},{format_ass_time(end + time_offset)},Subtitle,,0,0,0,,{escape_ass_text(wrap_caption_text(block))}"
        )

    output_path.write_text("\n".join(lines), encoding="utf-8")
    return len(subtitle_entries), timing_mode


def write_video_preview(
    video_path: Path,
    poster_path: Path | None,
    title_text: str,
    output_path: Path,
) -> None:
    display_title = html.escape(title_text.strip() or "Video preview")
    poster_attr = ""
    if poster_path and poster_path.exists() and poster_path.parent == video_path.parent:
        poster_attr = f' poster="{html.escape(poster_path.name, quote=True)}"'
    content = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{display_title}</title>
  <style>
    html, body {{
      margin: 0;
      min-height: 100%;
      background: #111;
      color: #fff;
      font-family: "Microsoft YaHei UI", sans-serif;
    }}
    body {{
      display: grid;
      place-items: center;
      padding: 24px;
    }}
    video {{
      width: min(100%, 540px);
      max-height: calc(100vh - 48px);
      background: #000;
      box-shadow: 0 20px 80px rgba(0, 0, 0, 0.45);
    }}
  </style>
</head>
<body>
  <video controls autoplay playsinline src="{html.escape(video_path.name, quote=True)}"{poster_attr}></video>
</body>
</html>
"""
    output_path.write_text(content, encoding="utf-8")


def build_slideshow(slides: list[Path], durations: list[float], output_path: Path) -> None:
    if len(slides) > 1 and len(slides) <= 80:
        build_slideshow_with_transitions(slides, durations, output_path)
        return

    concat_file = output_path.with_suffix(".txt")
    lines: list[str] = []
    for slide, duration in zip(slides, durations):
        lines.append(f"file '{slide.as_posix()}'")
        lines.append(f"duration {max(duration, 0.2):.3f}")
    lines.append(f"file '{slides[-1].as_posix()}'")
    concat_file.write_text("\n".join(lines), encoding="utf-8")

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-vf",
        f"fps=30,scale={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        str(output_path),
    ]
    run(cmd)


def build_slideshow_with_transitions(slides: list[Path], durations: list[float], output_path: Path) -> None:
    transition_duration = min(0.35, max(0.12, min(durations) / 3))
    input_args: list[str] = []
    for index, slide in enumerate(slides):
        clip_duration = max(durations[index], 0.2)
        if index < len(slides) - 1:
            clip_duration += transition_duration
        input_args.extend(["-loop", "1", "-t", f"{clip_duration:.3f}", "-i", str(slide)])

    filter_parts: list[str] = []
    for index in range(len(slides)):
        filter_parts.append(
            f"[{index}:v]fps=30,scale={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,"
            f"setsar=1,format=yuv420p[v{index}]"
        )

    active = "[v0]"
    cumulative = 0.0
    for index in range(1, len(slides)):
        cumulative += max(durations[index - 1], 0.2)
        out_label = f"[xf{index}]"
        filter_parts.append(
            f"{active}[v{index}]xfade=transition=fade:duration={transition_duration:.3f}:"
            f"offset={cumulative:.3f}{out_label}"
        )
        active = out_label

    cmd = [
        "ffmpeg",
        "-y",
        *input_args,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        active,
        "-t",
        f"{sum(durations):.3f}",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        str(output_path),
    ]
    run(cmd)


def find_broll_videos(inputs_dir: Path) -> list[tuple[Path, str]]:
    broll_dir = inputs_dir / BROLL_FIELD_NAME
    videos: list[tuple[Path, str]] = []
    names: dict[str, str] = {}
    manifest_path = broll_dir / "manifest.json"
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                names = {str(key): str(value) for key, value in loaded.items()}
        except Exception:
            names = {}
    if broll_dir.exists():
        videos.extend(
            (p, names.get(p.name, p.stem))
            for p in sorted(broll_dir.iterdir())
            if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
        )
    videos.extend(
        (p, p.stem) for p in sorted(p for p in inputs_dir.glob(f"{BROLL_FIELD_NAME}.*") if p.suffix.lower() in VIDEO_EXTENSIONS)
    )
    return videos


def read_text_choice(inputs_dir: Path, name: str) -> str:
    path = inputs_dir / f"{name}.txt"
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").lstrip("\ufeff").strip()


def pick_broll_choice(broll_videos: list[tuple[Path, str]], choice: str) -> tuple[Path | None, str | None]:
    if not choice:
        return None, None
    if choice.startswith("index:"):
        try:
            index = int(choice.split(":", 1)[1])
        except ValueError:
            index = -1
        if 0 <= index < len(broll_videos):
            path, label = broll_videos[index]
            return path, label
    for path, label in broll_videos:
        if choice in {label, path.name, path.stem}:
            return path, label
    return None, None


def text_terms(text: str) -> set[str]:
    lowered = text.lower()
    terms = set(re.findall(r"[a-z0-9][a-z0-9._+-]{1,}", lowered))
    cjk_chars = "".join(re.findall(r"[\u4e00-\u9fff]", lowered))
    for size in (2, 3, 4):
        terms.update(cjk_chars[index : index + size] for index in range(max(len(cjk_chars) - size + 1, 0)))
    return {term for term in terms if term.strip()}


def relevance_score(query_terms: set[str], candidate_terms: set[str]) -> float:
    if not query_terms or not candidate_terms:
        return 0.0
    overlap = query_terms & candidate_terms
    if not overlap:
        return 0.0
    return len(overlap) / math.sqrt(len(query_terms) * len(candidate_terms))


def transcribe_broll_segments(video_path: Path, source_label: str, model) -> list[BrollSegment]:
    duration = ffprobe_duration(video_path)
    segments: list[BrollSegment] = []
    filename_text = Path(source_label).stem.replace("_", " ")
    if model is not None:
        try:
            raw_segments, _ = model.transcribe(
                str(video_path),
                language="zh",
                vad_filter=True,
                word_timestamps=False,
            )
            for raw in raw_segments:
                spoken_text = (getattr(raw, "text", "") or "").strip()
                start = clamp(float(getattr(raw, "start", 0.0)), 0.0, duration)
                raw_end = float(getattr(raw, "end", duration))
                end = min(max(raw_end, start + 0.2), duration)
                if end <= start:
                    end = min(start + 0.2, duration)
                if spoken_text:
                    searchable = f"{filename_text} {spoken_text}"
                    segments.append(BrollSegment(video_path, start, end, searchable, text_terms(searchable)))
        except Exception:
            segments = []
    if not segments:
        searchable = filename_text or video_path.name
        segments.append(BrollSegment(video_path, 0.0, duration, searchable, text_terms(searchable)))
    return segments


def build_broll_index(videos: list[tuple[Path, str]]) -> tuple[list[BrollSegment], str]:
    if not videos:
        return [], "none"
    model = None
    mode = "filename_fallback"
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel("base", device="cpu", compute_type="int8")
        mode = "video_audio_asr"
    except Exception:
        model = None
    segments: list[BrollSegment] = []
    for video, source_label in videos:
        segments.extend(transcribe_broll_segments(video, source_label, model))
    return segments, mode


def select_broll_segment(
    script_segment: str,
    broll_segments: list[BrollSegment],
    usage: dict[Path, int],
) -> tuple[BrollSegment | None, float]:
    query_terms = text_terms(script_segment)
    best_segment: BrollSegment | None = None
    best_score = 0.0
    for candidate in broll_segments:
        score = relevance_score(query_terms, candidate.terms) - (usage.get(candidate.path, 0) * 0.01)
        if score > best_score:
            best_score = score
            best_segment = candidate
    if best_segment is None or best_score < BROLL_MATCH_THRESHOLD:
        return None, best_score
    usage[best_segment.path] = usage.get(best_segment.path, 0) + 1
    return best_segment, best_score


def sequential_broll_segment(segment: BrollSegment, cursor: float, duration: float) -> BrollSegment:
    span = max(segment.duration, 0.2)
    offset = cursor % span
    start = min(segment.start + offset, max(segment.end - 0.05, segment.start))
    end = min(start + max(duration, 0.2), segment.end)
    return BrollSegment(segment.path, start, max(end, start + 0.05), segment.text, segment.terms)


def render_middle_segment(entry: dict, duration: float, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    safe_duration = max(duration, 0.2)
    if entry["type"] == "broll":
        segment: BrollSegment = entry["segment"]
        source_duration = ffprobe_duration(segment.path)
        source_start = min(max(segment.start, 0.0), max(source_duration - 0.05, 0.0))
        input_args = ["-ss", f"{source_start:.3f}", "-i", str(segment.path)]
        if source_start + safe_duration > source_duration:
            input_args = ["-stream_loop", "-1", *input_args]
        cmd = [
            "ffmpeg",
            "-y",
            *input_args,
            "-t",
            f"{safe_duration:.3f}",
            "-an",
            "-vf",
            f"fps=30,scale={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            str(output_path),
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-t",
            f"{safe_duration:.3f}",
            "-i",
            str(entry["path"]),
            "-an",
            "-vf",
            f"fps=30,scale={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            str(output_path),
        ]
    run(cmd)


def build_middle_sequence(
    slides: list[Path],
    script_segments: list[str],
    durations: list[float],
    broll_segments: list[BrollSegment],
    output_path: Path,
    work_dir: Path,
) -> list[dict]:
    transition_duration = min(0.35, max(0.12, min(durations) / 3)) if len(durations) > 1 else 0.0
    usage: dict[Path, int] = {}
    fallback_cursors: dict[Path, float] = {}
    segment_paths: list[Path] = []
    matches: list[dict] = []
    for index, (script_segment, duration) in enumerate(zip(script_segments, durations)):
        clip_duration = max(duration, 0.2) + (transition_duration if index < len(durations) - 1 else 0.0)
        slide = slides[index] if index < len(slides) else None
        selected, score = select_broll_segment(script_segment, broll_segments, usage)
        if selected:
            entry = {"type": "broll", "segment": selected}
            matches.append(
                {
                    "index": index + 1,
                    "source": selected.path.name,
                    "start": round(selected.start, 3),
                    "end": round(selected.end, 3),
                    "score": round(score, 4),
                    "script": script_segment,
                }
            )
        elif slide:
            entry = {"type": "slide", "path": slide}
        else:
            base_segment = broll_segments[index % len(broll_segments)]
            cursor = fallback_cursors.get(base_segment.path, 0.0)
            selected = sequential_broll_segment(base_segment, cursor, clip_duration)
            fallback_cursors[base_segment.path] = cursor + max(duration, 0.2)
            usage[selected.path] = usage.get(selected.path, 0) + 1
            entry = {"type": "broll", "segment": selected}
            matches.append(
                {
                    "index": index + 1,
                    "source": selected.path.name,
                    "start": round(selected.start, 3),
                    "end": round(selected.end, 3),
                    "score": round(score, 4),
                    "script": script_segment,
                    "fallback": True,
                }
            )
        segment_path = work_dir / f"middle_segment_{index + 1:03d}.mp4"
        render_middle_segment(entry, clip_duration, segment_path)
        segment_paths.append(segment_path)

    if len(segment_paths) == 1:
        shutil.copy2(segment_paths[0], output_path)
        return matches

    if len(segment_paths) > 80:
        concat_file = output_path.with_suffix(".segments.txt")
        concat_file.write_text(
            "\n".join(f"file '{path.as_posix()}'" for path in segment_paths),
            encoding="utf-8",
        )
        run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-an",
                "-t",
                f"{sum(durations):.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-pix_fmt",
                "yuv420p",
                str(output_path),
            ]
        )
        return matches

    input_args: list[str] = []
    for path in segment_paths:
        input_args.extend(["-i", str(path)])

    filter_parts: list[str] = []
    for index in range(len(segment_paths)):
        filter_parts.append(f"[{index}:v]setpts=PTS-STARTPTS[v{index}]")

    active = "[v0]"
    cumulative = 0.0
    for index in range(1, len(segment_paths)):
        cumulative += max(durations[index - 1], 0.2)
        out_label = f"[xfm{index}]"
        filter_parts.append(
            f"{active}[v{index}]xfade=transition=fade:duration={transition_duration:.3f}:"
            f"offset={cumulative:.3f}{out_label}"
        )
        active = out_label

    run(
        [
            "ffmpeg",
            "-y",
            *input_args,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            active,
            "-t",
            f"{sum(durations):.3f}",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            str(output_path),
        ]
    )
    return matches


def sanitize_dir_name(text: str, max_length: int = 60) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", text.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("_.")
    return cleaned[:max_length] or "untitled"


def read_output_root(inputs_dir: Path) -> Path:
    path = inputs_dir / "output_dir.txt"
    if not path.exists():
        return OUTPUT_DIR

    raw_value = path.read_text(encoding="utf-8").lstrip("\ufeff").strip().strip('"')
    if not raw_value:
        return OUTPUT_DIR

    expanded = Path(os.path.expandvars(raw_value)).expanduser()
    return expanded if expanded.is_absolute() else (ROOT / expanded).resolve()


def pick_optional(inputs_dir: Path, stem: str) -> Path | None:
    matches = sorted(inputs_dir.glob(f"{stem}.*"))
    return matches[0] if matches else None


FIXED_FIELD_NAMES = ("background_video", "bgm_audio", "intro_video", "outro_video")


def read_active_map() -> dict[str, str | None]:
    active_path = FIXED_DIR / "active.json"
    if not active_path.exists():
        return {name: None for name in FIXED_FIELD_NAMES}
    try:
        data = json.loads(active_path.read_text(encoding="utf-8"))
        return {name: data.get(name) or None for name in FIXED_FIELD_NAMES}
    except Exception:
        return {name: None for name in FIXED_FIELD_NAMES}


def pick_fixed(field_name: str) -> Path | None:
    sub = FIXED_DIR / field_name
    if not sub.exists() or not sub.is_dir():
        return None
    active_name = read_active_map().get(field_name)
    if active_name:
        target = sub / active_name
        if target.exists() and target.is_file():
            return target
    files = sorted(p for p in sub.iterdir() if p.is_file())
    return files[0] if files else None


def compose_video(job_dir: Path) -> dict:
    inputs_dir = job_dir / "input"
    work_dir = job_dir / "work"
    output_dir = job_dir / "output"
    slides_dir = work_dir / "slides"
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    slide_document_path = pick_optional(inputs_dir, "ppt_file")
    background_path = pick_optional(inputs_dir, "background_video") or pick_fixed("background_video")
    voiceover_path = pick_optional(inputs_dir, "voiceover_audio")
    bgm_path = pick_optional(inputs_dir, "bgm_audio") or pick_fixed("bgm_audio")
    broll_videos = find_broll_videos(inputs_dir)
    intro_upload_path = pick_optional(inputs_dir, "intro_video")
    outro_upload_path = pick_optional(inputs_dir, "outro_video")
    intro_broll_path, intro_broll_label = pick_broll_choice(broll_videos, read_text_choice(inputs_dir, "intro_broll_choice"))
    outro_broll_path, outro_broll_label = pick_broll_choice(broll_videos, read_text_choice(inputs_dir, "outro_broll_choice"))
    intro_path = intro_upload_path or intro_broll_path or pick_fixed("intro_video")
    outro_path = outro_upload_path or outro_broll_path or pick_fixed("outro_video")
    cover_path = pick_optional(inputs_dir, "cover_image")
    script_path = inputs_dir / "script_text.txt"
    title_path = inputs_dir / "title_text.txt"
    title_keywords = read_text_choice(inputs_dir, "title_keywords")
    script_keywords = read_text_choice(inputs_dir, "script_keywords")

    if not script_path.exists() or not voiceover_path:
        raise BuildError("Missing one or more required inputs.")
    if not slide_document_path and not broll_videos:
        raise BuildError("请至少上传 PPT/PDF 文件或相关素材视频中的一种。")
    if not background_path:
        raise BuildError("\u80cc\u666f\u89c6\u9891\u672a\u914d\u7f6e\uff1a\u8bf7\u5148\u5728\u914d\u7f6e\u9762\u677f\u4e0a\u4f20\u56fa\u5b9a\u80cc\u666f\u89c6\u9891\u3002")
    if not bgm_path:
        raise BuildError("\u80cc\u666f\u97f3\u4e50\u672a\u914d\u7f6e\uff1a\u8bf7\u5148\u5728\u914d\u7f6e\u9762\u677f\u4e0a\u4f20\u56fa\u5b9a\u80cc\u666f\u97f3\u4e50\u3002")

    script_text = script_path.read_text(encoding="utf-8").lstrip("\ufeff").strip()
    title_text = title_path.read_text(encoding="utf-8").lstrip("\ufeff").strip() if title_path.exists() else ""
    selected_output_root = read_output_root(inputs_dir)
    if not script_text:
        raise BuildError("Script text is empty.")
    selected_output_root.mkdir(parents=True, exist_ok=True)
    voice_volume = FIXED_VOICE_VOLUME
    bgm_volume = FIXED_BGM_VOLUME
    sound_effects_enabled = read_bool_setting(
        inputs_dir,
        "sound_effects_enabled",
        False,
    )
    sound_effects_volume = int(
        clamp(
            read_audio_volume_setting(
                inputs_dir,
                "sound_effects_volume",
                DEFAULT_SFX_VOLUME,
            ),
            0,
            100,
        )
    )
    voice_loudnorm_i = volume_to_loudnorm_i(voice_volume, VOICE_LOUDNORM_I)
    bgm_loudnorm_i = volume_to_loudnorm_i(bgm_volume, BGM_LOUDNORM_I)

    slides = export_document_pages(slide_document_path, slides_dir) if slide_document_path else []
    voiceover_duration = ffprobe_duration(voiceover_path)
    intro_duration = ffprobe_duration(intro_path) if intro_path else 0.0
    outro_duration = ffprobe_duration(outro_path) if outro_path else 0.0

    notes: list[str] = []
    if title_keywords:
        notes.append(f"视频标题关键词：{title_keywords}")
    if script_keywords:
        notes.append(f"口播文案关键词：{script_keywords}")
    reserved = intro_duration + outro_duration
    minimum_middle = 0.5 if slides else 0.0
    if reserved > max(voiceover_duration - minimum_middle, 0.0) and reserved > 0:
        scale = max((voiceover_duration - minimum_middle) / reserved, 0.0)
        intro_duration *= scale
        outro_duration *= scale
        notes.append("开头和结尾素材总时长超过口播音频，已按比例自动裁切。")

    middle_duration = max(voiceover_duration - intro_duration - outro_duration, 0.2)
    broll_segments, broll_mode = build_broll_index(broll_videos)
    if slides:
        script_segments = segment_script(script_text, len(slides))
    else:
        script_segments = split_subtitle_blocks(script_text)
        if len(script_segments) > 24:
            target_count = 24
            script_segments = [
                "".join(script_segments[round(index * len(script_segments) / target_count) : round((index + 1) * len(script_segments) / target_count)]).strip()
                for index in range(target_count)
            ]
        if not script_segments:
            script_segments = [script_text]
    slide_timing_mode = "duration_weighted"
    if script_segments:
        slide_durations, slide_timing_mode = get_audio_aligned_window_durations(
            voiceover_path,
            script_segments,
            voiceover_duration,
            middle_duration,
            intro_duration,
            max(voiceover_duration - outro_duration, intro_duration),
        )
    else:
        slide_durations = allocate_durations(script_segments, middle_duration)

    slideshow_path = work_dir / "middle.mp4"
    broll_matches: list[dict] = []
    if broll_segments:
        broll_matches = build_middle_sequence(
            slides,
            script_segments,
            slide_durations,
            broll_segments,
            slideshow_path,
            work_dir / "middle_segments",
        )
    else:
        build_slideshow(slides, slide_durations, slideshow_path)
    cover_hold_duration = COVER_HOLD_DURATION if cover_path else 0.0
    total_duration = voiceover_duration + cover_hold_duration
    sound_effect_events: list[dict] = []
    sound_effect_track: Path | None = None
    opening_sound_effect_path = pick_optional(inputs_dir, "opening_sfx")
    transition_sound_effect_path = pick_optional(inputs_dir, "transition_sfx")
    if sound_effects_enabled and sound_effects_volume > 0:
        if opening_sound_effect_path:
            sound_effect_events.append(
                {
                    "type": "opening",
                    "time": round(min(cover_hold_duration + 0.12, max(total_duration - 0.05, 0.0)), 3),
                }
            )
        if transition_sound_effect_path:
            transition_cursor = cover_hold_duration + intro_duration
            for duration in slide_durations[:-1]:
                transition_cursor += duration
                if transition_cursor < total_duration - 0.08:
                    sound_effect_events.append(
                        {
                            "type": "transition",
                            "time": round(transition_cursor, 3),
                        }
                    )
        if sound_effect_events:
            sound_effect_track = build_sound_effect_track(
                opening_sound_effect_path,
                transition_sound_effect_path,
                sound_effect_events,
                total_duration,
                sound_effects_volume,
                work_dir / "sound_effects.wav",
            )
        if sound_effect_track:
            notes.append(f"已添加 {len(sound_effect_events)} 个用户提供的自定义音效。")
        else:
            notes.append("未提供可用的自定义音效，本次不添加音效。")
    else:
        notes.append("音效已关闭；系统不再提供默认音效。")
    ass_path = work_dir / "captions.ass"
    subtitle_count, subtitle_timing_mode = write_ass_subtitles(
        title_text,
        script_text,
        voiceover_path,
        voiceover_duration,
        ass_path,
        time_offset=cover_hold_duration,
    )

    dir_name = sanitize_dir_name(title_text) if title_text else job_dir.name
    titled_output_dir = selected_output_root / dir_name
    titled_output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / "final.mp4"

    input_args = [
        "-stream_loop",
        "-1",
        "-i",
        str(background_path),
    ]
    stream_indexes = {"bg": 0}

    if cover_hold_duration > 0:
        stream_indexes["cover"] = len(stream_indexes)
        input_args.extend(["-loop", "1", "-t", f"{cover_hold_duration:.3f}", "-i", str(cover_path)])

    if intro_path:
        stream_indexes["intro"] = len(stream_indexes)
        input_args.extend(["-i", str(intro_path)])

    stream_indexes["middle"] = len(stream_indexes)
    input_args.extend(["-i", str(slideshow_path)])

    if outro_path:
        stream_indexes["outro"] = len(stream_indexes)
        input_args.extend(["-i", str(outro_path)])

    stream_indexes["voice"] = len(stream_indexes)
    input_args.extend(["-i", str(voiceover_path)])

    stream_indexes["bgm"] = len(stream_indexes)
    input_args.extend(["-stream_loop", "-1", "-i", str(bgm_path)])

    if sound_effect_track:
        stream_indexes["sfx"] = len(stream_indexes)
        input_args.extend(["-i", str(sound_effect_track)])

    filter_parts: list[str] = [
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1[bg]"
    ]
    active_video = "[bg]"
    if "cover" in stream_indexes:
        idx = stream_indexes["cover"]
        filter_parts.append(
            f"[{idx}:v]trim=0:{cover_hold_duration:.3f},setpts=PTS-STARTPTS,"
            "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1[coverfg]"
        )
        filter_parts.append(
            f"{active_video}[coverfg]overlay=0:0:enable='between(t,0,{cover_hold_duration:.3f})'[vcover]"
        )
        active_video = "[vcover]"

    xd = SEGMENT_XFADE
    intro_start = cover_hold_duration
    intro_end = cover_hold_duration + intro_duration
    if "intro" in stream_indexes:
        idx = stream_indexes["intro"]
        fade_out = f"fade=t=out:st={max(intro_duration - xd, 0):.3f}:d={xd:.3f},"
        filter_parts.append(
            f"[{idx}:v]trim=0:{intro_duration:.3f},setpts=PTS-STARTPTS,"
            f"{fade_out}"
            f"setpts=PTS+{intro_start:.3f}/TB,"
            f"scale={INTRO_OUTRO_WIDTH}:{INTRO_OUTRO_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={INTRO_OUTRO_WIDTH}:{INTRO_OUTRO_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black[introfg]"
        )
        filter_parts.append(
            f"{active_video}[introfg]overlay=(W-w)/2:{MAIN_FRAME_Y}:enable='between(t,{intro_start:.3f},{intro_end:.3f})'[v1]"
        )
        active_video = "[v1]"

    middle_start = cover_hold_duration + intro_duration
    middle_end = middle_start + middle_duration
    middle_idx = stream_indexes["middle"]
    mid_fade_in = f"fade=t=in:st=0:d={xd:.3f},"
    mid_fade_out = f"fade=t=out:st={max(middle_duration - xd, 0):.3f}:d={xd:.3f},"
    filter_parts.append(
        f"[{middle_idx}:v]trim=0:{middle_duration:.3f},setpts=PTS-STARTPTS,"
        f"{mid_fade_in}{mid_fade_out}"
        f"setpts=PTS+{middle_start:.3f}/TB,"
        f"scale={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={MAIN_FRAME_WIDTH}:{MAIN_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black[middlefg]"
    )
    filter_parts.append(
        f"{active_video}[middlefg]overlay=(W-w)/2:{MAIN_FRAME_Y}:enable='between(t,{middle_start:.3f},{middle_end:.3f})'[v2]"
    )
    active_video = "[v2]"

    if "outro" in stream_indexes:
        idx = stream_indexes["outro"]
        outro_start = max(total_duration - outro_duration, 0.0)
        fade_in = f"fade=t=in:st=0:d={xd:.3f},"
        filter_parts.append(
            f"[{idx}:v]trim=0:{outro_duration:.3f},setpts=PTS-STARTPTS,"
            f"{fade_in}"
            f"setpts=PTS+{outro_start:.3f}/TB,"
            f"scale={INTRO_OUTRO_WIDTH}:{INTRO_OUTRO_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={INTRO_OUTRO_WIDTH}:{INTRO_OUTRO_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black[outrofg]"
        )
        filter_parts.append(
            f"{active_video}[outrofg]overlay=(W-w)/2:{MAIN_FRAME_Y}:enable='between(t,{outro_start:.3f},{total_duration:.3f})'[v3]"
        )
        active_video = "[v3]"

    voice_idx = stream_indexes["voice"]
    bgm_idx = stream_indexes["bgm"]
    voice_delay_ms = int(round(cover_hold_duration * 1000))
    voice_delay_filter = f"adelay={voice_delay_ms}|{voice_delay_ms}," if voice_delay_ms > 0 else ""
    filter_parts.append(
        f"[{voice_idx}:a]atrim=0:{voiceover_duration:.3f},asetpts=PTS-STARTPTS,"
        "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"{voice_delay_filter}"
        "dynaudnorm=f=75:g=15:p=0.85:m=8:s=8,"
        f"loudnorm=I={voice_loudnorm_i}:TP={VOICE_LOUDNORM_TP}:LRA={VOICE_LOUDNORM_LRA},"
        "alimiter=limit=0.95:level=false[voice_mix]"
    )
    filter_parts.append(
        f"[{bgm_idx}:a]atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS,"
        "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
        f"loudnorm=I={bgm_loudnorm_i}:TP={BGM_LOUDNORM_TP}:LRA={BGM_LOUDNORM_LRA}[bgm_mix]"
    )
    filter_parts.append(
        "[voice_mix][bgm_mix]amix=inputs=2:duration=longest:normalize=0[base_mixed]"
    )
    filter_parts.append(
        f"[base_mixed]alimiter=limit=0.95:level=false,loudnorm=I={FINAL_LOUDNORM_I}:"
        f"TP={FINAL_LOUDNORM_TP}:LRA={FINAL_LOUDNORM_LRA}[bed_mix]"
    )
    if "sfx" in stream_indexes:
        sfx_idx = stream_indexes["sfx"]
        filter_parts.append(
            f"[{sfx_idx}:a]atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS,"
            "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[sfx_mix]"
        )
        filter_parts.append(
            "[bed_mix][sfx_mix]amix=inputs=2:duration=longest:normalize=0,"
            "alimiter=limit=0.95:level=false,aresample=48000,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
        )
    else:
        filter_parts.append(
            "[bed_mix]aresample=48000,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
        )
    ass_filter_path = ass_path.as_posix().replace(":", r"\:")
    filter_parts.append(f"{active_video}subtitles='{ass_filter_path}'[vfinal]")
    active_video = "[vfinal]"

    cmd = [
        "ffmpeg",
        "-y",
        *input_args,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        active_video,
        "-map",
        "[aout]",
        "-t",
        f"{total_duration:.3f}",
        "-c:v",
        "libx264",
        "-profile:v",
        "main",
        "-level",
        "4.0",
        "-bf",
        "0",
        "-refs",
        "2",
        "-preset",
        "medium",
        "-b:v",
        "2000k",
        "-maxrate",
        "2600k",
        "-bufsize",
        "4000k",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-tag:v",
        "avc1",
        "-movflags",
        "+faststart",
        str(final_path),
    ]
    run(cmd)

    poster_path = None
    if cover_path:
        poster_path = titled_output_dir / f"poster{cover_path.suffix.lower()}"
        shutil.copy2(cover_path, poster_path)
        notes.append(f"封面图已作为开头 {COVER_HOLD_DURATION:.1f}s 静帧叠加到视频开始处。")
        notes.append("封面图已复制到输出文件夹，可直接作为封面使用。")
    else:
        notes.append("未提供封面图，开头不会有封面静帧；输出文件夹中不会生成 poster 文件。")

    final_output_path = titled_output_dir / "final.mp4"
    shutil.copy2(final_path, final_output_path)
    preview_path = titled_output_dir / "preview.html"
    write_video_preview(final_output_path, poster_path, title_text, preview_path)
    notes.append(f"成品视频已保存到 {titled_output_dir}")
    notes.append(f"如果系统默认播放器打不开视频，可打开浏览器预览页：{preview_path}")

    if not slides:
        notes.append("本次未上传 PPT/PDF，中间画面已全部使用相关素材视频自动截取拼接。")
    elif slide_timing_mode.startswith("asr_text_match"):
        notes.append("PPT/PDF 页面切换已按口播识别文本与文案匹配后的高精度时间轴分配，并添加短转场。")
    elif slide_timing_mode.startswith("asr_"):
        notes.append("PPT/PDF 页面切换已按口播音频识别时间轴分配，并添加短转场。")
    else:
        notes.append("PPT/PDF 页面切换已按文案长度兜底分配，并添加短转场。")
    if not intro_upload_path and intro_broll_path:
        notes.append(f"本次未单独上传开头视频，已使用素材视频作为开头：{intro_broll_label or intro_broll_path.name}")
    if not outro_upload_path and outro_broll_path:
        notes.append(f"本次未单独上传结尾视频，已使用素材视频作为结尾：{outro_broll_label or outro_broll_path.name}")
    if broll_videos:
        if broll_matches:
            notes.append(
                f"已从 {len(broll_videos)} 个素材视频中匹配并截取 {len(broll_matches)} 段相关画面；素材视频音频已全部静音。"
            )
        else:
            if slides:
                notes.append(
                    f"已读取 {len(broll_videos)} 个素材视频，但未找到足够相关的段落，本次中间画面仍使用 PPT/PDF 页面。"
                )
    notes.append("音频已按参考视频方向提升响度，口播显著优先、背景音乐仅保留低音量托底。")
    if subtitle_timing_mode.startswith("asr_text_match"):
        notes.append(f"字幕已按 {subtitle_count} 个单句生成，并使用口播识别文本与文案匹配后的高精度时间轴切换。")
    elif subtitle_timing_mode.startswith("asr_"):
        notes.append(f"字幕已按 {subtitle_count} 个单句生成，并优先使用口播音频识别时间轴切换。")
    else:
        notes.append(f"字幕已按 {subtitle_count} 个单句生成；语音识别对齐不可用时已按句子长度分配时间。")

    manifest = {
        "job_id": job_dir.name,
        "voiceover_duration": round(voiceover_duration, 3),
        "cover_hold_duration": round(cover_hold_duration, 3),
        "total_duration": round(total_duration, 3),
        "intro_duration": round(intro_duration, 3),
        "middle_duration": round(middle_duration, 3),
        "outro_duration": round(outro_duration, 3),
        "intro_source": {
            "path": str(intro_path) if intro_path else None,
            "from_broll": bool(not intro_upload_path and intro_broll_path),
            "label": intro_broll_label if not intro_upload_path and intro_broll_path else None,
        },
        "outro_source": {
            "path": str(outro_path) if outro_path else None,
            "from_broll": bool(not outro_upload_path and outro_broll_path),
            "label": outro_broll_label if not outro_upload_path and outro_broll_path else None,
        },
        "slides": [
            {
                "slide": slide.name,
                "duration": round(duration, 3),
                "script": segment,
            }
            for slide, duration, segment in zip(slides, slide_durations, script_segments)
        ],
        "output_root": str(selected_output_root),
        "output_directory": str(titled_output_dir),
        "output_video": str(final_output_path),
        "output_preview": str(preview_path),
        "poster_path": str(poster_path) if poster_path else None,
        "keywords": {
            "title": title_keywords,
            "script": script_keywords,
        },
        "subtitle_count": subtitle_count,
        "subtitle_timing_mode": subtitle_timing_mode,
        "slide_timing_mode": slide_timing_mode,
        "broll": {
            "uploaded_videos": [{"path": str(path), "original_name": label} for path, label in broll_videos],
            "index_mode": broll_mode,
            "matched_segments": broll_matches,
        },
        "audio_mix": {
            "voice_volume": voice_volume,
            "bgm_volume": bgm_volume,
            "sound_effects_enabled": bool(sound_effect_track),
            "sound_effects_volume": sound_effects_volume,
            "sound_effect_events": sound_effect_events if sound_effect_track else [],
            "opening_sound_effect": (
                str(opening_sound_effect_path) if opening_sound_effect_path else None
            ),
            "transition_sound_effect": (
                str(transition_sound_effect_path)
                if transition_sound_effect_path
                else None
            ),
            "automatic_opening_sound_effects": False,
            "automatic_transition_sound_effects": False,
            "custom_opening_sound_effect": bool(opening_sound_effect_path),
            "custom_transition_sound_effect": bool(transition_sound_effect_path),
            "voice_loudnorm_i": voice_loudnorm_i,
            "bgm_loudnorm_i": bgm_loudnorm_i,
            "final_loudnorm_i": FINAL_LOUDNORM_I,
            "bgm_ducking": "disabled; voice and background music sliders control the mix directly",
        },
        "notes": notes,
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2)
    (output_dir / "manifest.json").write_text(manifest_text, encoding="utf-8")
    (titled_output_dir / "manifest.json").write_text(manifest_text,
        encoding="utf-8",
    )
    return manifest


def create_job_dir(base_dir: Path | None = None) -> Path:
    target_base = base_dir or RUNS_DIR
    target_base.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex[:10]
    job_dir = target_base / job_id
    (job_dir / "input").mkdir(parents=True, exist_ok=True)
    return job_dir


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-dir", required=True)
    args = parser.parse_args()
    job_dir = Path(args.job_dir).resolve()
    try:
        manifest = compose_video(job_dir)
    except BuildError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    sys.stdout.buffer.write(json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.write(b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
