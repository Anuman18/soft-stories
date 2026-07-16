"""
tts_engine.py

Single entry point the pipeline calls for speech synthesis:

    Try Gemini TTS
        |-- success -> use Gemini audio
        |-- failure (API error, timeout, quota exceeded, unsupported
        |            voice/language, missing key, ...)
        |       -> automatically use Google Cloud TTS
        v
    request never fails just because of TTS

Both engines are always driven by the same LanguageInfo (see
language_detector.py) so the voice used is always consistent with the
detected/declared language of the text.
"""
import logging

import gemini_tts
import google_tts
from language_detector import LanguageInfo

logger = logging.getLogger("tts_engine")
logging.basicConfig(level=logging.INFO)


def synthesize(text: str, out_path: str, lang_info: LanguageInfo) -> str:
    """Generate speech for `text` at `out_path`. Returns which engine was
    actually used ("gemini" or "google"), for logging/debugging."""
    try:
        gemini_tts.synthesize(text, out_path, voice_name=lang_info.gemini_voice_name)
        return "gemini"
    except gemini_tts.GeminiTTSError as e:
        logger.warning(f"⚠️ Gemini TTS unavailable ({e}) - falling back to Google Cloud TTS")
    except Exception as e:  # belt-and-braces: never let a TTS engine break the request
        logger.warning(f"⚠️ Unexpected Gemini TTS error ({e}) - falling back to Google Cloud TTS")

    google_tts.synthesize(text, out_path, lang_info.bcp47_code, lang_info.google_voice_name)
    return "google"
