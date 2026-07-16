"""
language_detector.py

Single source of truth for "what language is this content in, and what
should we use to speak / caption it".

Resolution order:
  1. explicit language_code from the request (e.g. "hi-IN"), if recognised
  2. Unicode-script sniffing on the text (fast + very reliable for Indic
     scripts, doesn't need any external service)
  3. langdetect on the text (helps with English / romanized text)
  4. English fallback

Every other module (gemini_tts, google_tts, subtitle_generator) consumes the
LanguageInfo object this module produces, so the whole pipeline always stays
in sync on which language is being spoken / captioned.
"""
import os
from dataclasses import dataclass
from typing import Optional

try:
    from langdetect import detect as _langdetect_detect
except ImportError:  # optional dependency, we degrade gracefully without it
    _langdetect_detect = None


@dataclass
class LanguageInfo:
    bcp47_code: str          # e.g. "hi-IN"  (used by Google Cloud TTS + subtitles)
    display_name: str        # e.g. "Hindi"
    google_voice_name: str   # default Google Cloud TTS voice for this language
    gemini_voice_name: str   # Gemini TTS voice persona to use
    font_path: str           # Unicode font capable of rendering this script


_FALLBACK_FONT = os.path.join("assets", "NotoSans-Regular.ttf")

# A single merged font (see merge_fonts.py) that covers every script this
# pipeline supports. If present, ALL languages use this one file -- only
# one font to manage. If it's missing, each language falls back to its own
# script-specific font under assets/fonts/, and finally to _FALLBACK_FONT.
_MULTILINGUAL_FONT = os.path.join("assets", "fonts", "Multilingual-Regular.ttf")


def _font(name: str) -> str:
    """Prefer the single merged multilingual font if it exists; otherwise
    prefer a script-specific font under assets/fonts/; otherwise fall back
    to the bundled NotoSans-Regular.ttf (Latin-only)."""
    if os.path.exists(_MULTILINGUAL_FONT):
        return _MULTILINGUAL_FONT
    candidate = os.path.join("assets", "fonts", name)
    return candidate if os.path.exists(candidate) else _FALLBACK_FONT


# Central registry -- add a new language here and everything else (TTS
# fallback, subtitle font, script sniffing target) picks it up automatically.
_LANGUAGE_REGISTRY = {
    "hi": LanguageInfo("hi-IN", "Hindi",      "hi-IN-Wavenet-D",  "Kore", _font("NotoSansDevanagari-Regular.ttf")),
    "mr": LanguageInfo("mr-IN", "Marathi",    "mr-IN-Wavenet-A",  "Kore", _font("NotoSansDevanagari-Regular.ttf")),
    "bn": LanguageInfo("bn-IN", "Bengali",    "bn-IN-Wavenet-A",  "Kore", _font("NotoSansBengali-Regular.ttf")),
    "ta": LanguageInfo("ta-IN", "Tamil",      "ta-IN-Wavenet-A",  "Kore", _font("NotoSansTamil-Regular.ttf")),
    "te": LanguageInfo("te-IN", "Telugu",     "te-IN-Standard-A", "Kore", _font("NotoSansTelugu-Regular.ttf")),
    "ml": LanguageInfo("ml-IN", "Malayalam",  "ml-IN-Wavenet-A",  "Kore", _font("NotoSansMalayalam-Regular.ttf")),
    "kn": LanguageInfo("kn-IN", "Kannada",    "kn-IN-Wavenet-A",  "Kore", _font("NotoSansKannada-Regular.ttf")),
    "gu": LanguageInfo("gu-IN", "Gujarati",   "gu-IN-Wavenet-A",  "Kore", _font("NotoSansGujarati-Regular.ttf")),
    "pa": LanguageInfo("pa-IN", "Punjabi",    "pa-IN-Wavenet-A",  "Kore", _font("NotoSansGurmukhi-Regular.ttf")),
    "en": LanguageInfo("en-IN", "English",    "en-IN-Wavenet-D",  "Kore", _font("NotoSans-Regular.ttf")),
}

# Unicode block ranges used to sniff a language directly from native-script
# text, without needing a network call or heavy model.
_SCRIPT_RANGES = {
    "hi": (0x0900, 0x097F),  # Devanagari (shared by Hindi & Marathi)
    "bn": (0x0980, 0x09FF),  # Bengali
    "pa": (0x0A00, 0x0A7F),  # Gurmukhi (Punjabi)
    "gu": (0x0A80, 0x0AFF),  # Gujarati
    "ta": (0x0B80, 0x0BFF),  # Tamil
    "te": (0x0C00, 0x0C7F),  # Telugu
    "kn": (0x0C80, 0x0CFF),  # Kannada
    "ml": (0x0D00, 0x0D7F),  # Malayalam
}


def _sniff_script(text: str) -> Optional[str]:
    for ch in text:
        cp = ord(ch)
        for lang, (lo, hi) in _SCRIPT_RANGES.items():
            if lo <= cp <= hi:
                return lang
    return None


def _lang_key_from_code(language_code: Optional[str]) -> Optional[str]:
    if not language_code:
        return None
    return language_code.split("-")[0].strip().lower()


def detect_language(language_code: Optional[str] = None,
                     language_name: Optional[str] = None,
                     text: Optional[str] = None) -> LanguageInfo:
    """
    language_code / language_name are exactly the fields already present in
    the existing API payload (e.g. "hi-IN" / "hi-IN-Wavenet-D"), so existing
    callers/requests keep working unchanged. `text` is used only when
    language_code is missing or unrecognised.
    """
    key = _lang_key_from_code(language_code)

    if not key or key not in _LANGUAGE_REGISTRY:
        if text:
            key = _sniff_script(text)
        if not key and text and _langdetect_detect:
            try:
                detected = _langdetect_detect(text)
                key = detected.split("-")[0].lower()
            except Exception:
                key = None

    info = _LANGUAGE_REGISTRY.get(key, _LANGUAGE_REGISTRY["en"])

    # Keep explicit caller-provided values (backward compatible with the
    # existing payload) but fill in sensible per-language defaults otherwise.
    bcp47 = language_code if language_code else info.bcp47_code
    google_voice = language_name if language_name else info.google_voice_name

    return LanguageInfo(
        bcp47_code=bcp47,
        display_name=info.display_name,
        google_voice_name=google_voice,
        gemini_voice_name=info.gemini_voice_name,
        font_path=info.font_path,
    )
