"""
gemini_tts.py

Primary voice-generation engine. Wraps Google's Gemini TTS model.

Gemini TTS auto-detects the spoken language from the input text's script,
so as long as the text is passed in its native script (Hindi, Bengali,
Tamil, etc.) the generated speech will be in that language -- no separate
language parameter needed.

Any failure (missing SDK/key, API error, quota exceeded, timeout,
unsupported voice, network error, empty response, ...) raises
GeminiTTSError. Callers (tts_engine.py) treat that as a signal to
transparently fall back to Google Cloud TTS -- this module never lets a
failure bubble up as anything else, and never fails the overall request.
"""
import io
import os
import wave

from pydub import AudioSegment

try:
    from google import genai
    from google.genai import types
except ImportError:  # SDK not installed -> synthesize() will raise cleanly
    genai = None
    types = None

GEMINI_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DEFAULT_VOICE = "Kore"
REQUEST_TIMEOUT_SECONDS = int(os.environ.get("GEMINI_TTS_TIMEOUT", "30"))

_client = None


class GeminiTTSError(Exception):
    """Raised for any Gemini TTS failure. Callers should fall back to Google TTS."""


def _get_client():
    global _client
    if _client is None:
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


def _pcm_to_mp3(pcm_bytes: bytes, out_path: str, sample_rate: int = 24000):
    """Gemini returns raw 16-bit mono PCM audio. Wrap it in an in-memory WAV
    container, then let pydub transcode it to the mp3 the rest of the
    pipeline (ffmpeg concat, mediainfo duration checks) already expects."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    buf.seek(0)
    audio = AudioSegment.from_wav(buf)
    audio.export(out_path, format="mp3")


def synthesize(text: str, out_path: str, voice_name: str = DEFAULT_VOICE):
    """Generate speech for `text` and write it to `out_path` as an mp3.
    Raises GeminiTTSError on ANY failure -- never raises anything else."""
    if genai is None or types is None:
        raise GeminiTTSError("google-genai SDK is not installed")
    if not GEMINI_API_KEY:
        raise GeminiTTSError("GEMINI_API_KEY is not configured")
    if not text or not text.strip():
        raise GeminiTTSError("empty text passed to Gemini TTS")

    try:
        client = _get_client()
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=text,
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(
                            voice_name=voice_name
                        )
                    )
                ),
            ),
        )
    except Exception as e:
        # Covers auth errors, quota exceeded, timeouts, network errors,
        # unsupported voice names, etc. -- all treated the same way: fall back.
        raise GeminiTTSError(f"Gemini TTS request failed: {e}") from e

    candidates = getattr(response, "candidates", None)
    if not candidates:
        raise GeminiTTSError("Gemini TTS returned no candidates")

    parts = getattr(candidates[0].content, "parts", None) or []
    audio_part = next((p for p in parts if getattr(p, "inline_data", None)), None)
    if audio_part is None:
        raise GeminiTTSError("Gemini TTS returned no audio data")

    try:
        _pcm_to_mp3(audio_part.inline_data.data, out_path)
    except Exception as e:
        raise GeminiTTSError(f"Failed to decode Gemini TTS audio: {e}") from e

    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise GeminiTTSError("Gemini TTS produced an empty audio file")
