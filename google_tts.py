"""
google_tts.py

Fallback voice-generation engine (Google Cloud Text-to-Speech). This is the
same engine the pipeline used exclusively before this update; it is now
invoked automatically -- and only -- when Gemini TTS fails, so it never
changes behaviour for anyone unless Gemini is unavailable.
"""
from google.cloud import texttospeech

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = texttospeech.TextToSpeechClient()
    return _client


def synthesize(text: str, out_path: str, language_code: str, voice_name: str,
               speaking_rate: float = 0.85):
    client = _get_client()
    synthesis_input = texttospeech.SynthesisInput(text=text)
    voice = texttospeech.VoiceSelectionParams(language_code=language_code, name=voice_name)
    config = texttospeech.AudioConfig(
        audio_encoding=texttospeech.AudioEncoding.MP3,
        speaking_rate=speaking_rate,
    )
    response = client.synthesize_speech(input=synthesis_input, voice=voice, audio_config=config)
    with open(out_path, "wb") as out:
        out.write(response.audio_content)
