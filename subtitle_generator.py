"""
subtitle_generator.py

Everything related to subtitles:
  - burned-in PNG subtitle frames used by the existing ffmpeg overlay
    pipeline (same visual behaviour as before, now with per-language,
    Unicode-correct font selection so Bengali/Tamil/Telugu/Malayalam/
    Kannada/Gujarati/Punjabi/Devanagari all render properly instead of
    falling back to a Latin-only font)
  - standalone .srt / .vtt files, timed to match the generated audio,
    always in the same language/script as the spoken audio (never
    translated to English)
"""
import os
import textwrap

from PIL import Image, ImageDraw, ImageFont

WIDTH = 720
HEIGHT = 1280
LOGO_HEIGHT = 100
FONT_SIZE = 36
_FALLBACK_FONT = os.path.join("assets", "NotoSans-Regular.ttf")

_font_cache = {}


def _get_font(font_path: str, size: int = FONT_SIZE):
    key = (font_path, size)
    if key not in _font_cache:
        try:
            _font_cache[key] = ImageFont.truetype(font_path, size)
        except Exception:
            # Missing/corrupt script-specific font -> fall back rather than crash.
            _font_cache[key] = ImageFont.truetype(_FALLBACK_FONT, size)
    return _font_cache[key]


def create_subtitle_image(text, idx, i, clips_dir, font_path=_FALLBACK_FONT):
    """Render one subtitle frame as a transparent PNG. Unchanged visual
    layout/behaviour from the original pipeline -- only the font used is
    now selected per-language so native scripts render correctly."""
    total_height = HEIGHT + LOGO_HEIGHT
    img = Image.new("RGBA", (WIDTH, total_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _get_font(font_path)

    if not text or not text.strip():
        path = os.path.join(clips_dir, f"subtitle_{idx}_{i}.png")
        img.save(path)
        return path

    max_chars = 35
    lines = textwrap.wrap(text, width=max_chars)
    if not lines:
        lines = [text[:max_chars]] if text else [""]

    line_height = FONT_SIZE + 10
    total_text_height = len(lines) * line_height
    text_y = LOGO_HEIGHT + HEIGHT - 200 - total_text_height

    bg_padding = 25
    max_line_width = max((draw.textlength(line, font=font) for line in lines if line), default=0)

    if max_line_width > 0:
        bg_box = [
            (WIDTH - max_line_width) // 2 - bg_padding,
            text_y - bg_padding,
            (WIDTH + max_line_width) // 2 + bg_padding,
            text_y + total_text_height + bg_padding,
        ]
        draw.rounded_rectangle(bg_box, radius=20, fill=(0, 0, 0, 180))

        for line in lines:
            if line:
                w = draw.textlength(line, font=font)
                draw.text(((WIDTH - w) / 2, text_y), line, font=font, fill="white")
            text_y += line_height

    path = os.path.join(clips_dir, f"subtitle_{idx}_{i}.png")
    img.save(path)
    return path


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _format_vtt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def write_srt(entries, out_path):
    """entries: list of (start_seconds, end_seconds, text), text already in
    the spoken language/script -- never translated."""
    with open(out_path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(entries, start=1):
            f.write(f"{i}\n")
            f.write(f"{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n")
            f.write(f"{text}\n\n")
    return out_path


def write_vtt(entries, out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for start, end, text in entries:
            f.write(f"{_format_vtt_timestamp(start)} --> {_format_vtt_timestamp(end)}\n")
            f.write(f"{text}\n\n")
    return out_path
