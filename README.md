# Soft Story Video Pipeline — Updated TTS & Subtitle System

## What changed

1. **Gemini TTS is now the primary voice engine**, with Google Cloud TTS as an
   automatic, transparent fallback (quota exceeded, API error, timeout,
   unsupported voice/language, missing key, etc. — the request never fails
   because of TTS).
2. **Subtitles are now language-aware.** They are generated in the exact
   same language/script as the spoken audio and are never translated to
   English.
3. **Language is auto-detected** from `language_code`, or from the input
   text itself if `language_code` is missing/unrecognised — no hardcoded
   languages.
4. **Timed SRT + WebVTT subtitle files** are generated per request, synced
   to the actual generated audio.
5. **Unicode-correct subtitle rendering** via per-language font selection.
6. All existing routes, request/response shapes (only additive new fields),
   video generation, image slides, and overlay rendering are unchanged.

## New modules

| File | Responsibility |
|---|---|
| `language_detector.py` | Detects/resolves language → voice names + subtitle font |
| `gemini_tts.py` | Primary TTS engine (Gemini) |
| `google_tts.py` | Fallback TTS engine (Google Cloud TTS) — same engine used before |
| `tts_engine.py` | Orchestrates Gemini → Google fallback |
| `subtitle_generator.py` | Burned-in subtitle PNGs + `.srt` / `.vtt` export |
| `main_api_working.py` | FastAPI app / video pipeline (unchanged routes) |

## Setup

```bash
pip install -r requirements.txt
```

### 1. Create your `.env` file

Copy the example and fill in your key:

```bash
cp .env.example .env
```

Then edit `.env`:

```
GEMINI_API_KEY=your-gemini-api-key-here
```

`.env` is loaded automatically on startup (`python-dotenv`, wired into
`main_api_working.py`). Without `GEMINI_API_KEY` set, the pipeline still
works — every request will just transparently fall back to Google Cloud TTS
for every sentence, since Gemini won't be reachable.

### 2. Google Cloud TTS credentials (fallback engine)

Unchanged from before — make sure `assets/key.json` is a valid service
account key with Text-to-Speech API access. It's already wired up via
`GOOGLE_APPLICATION_CREDENTIALS` in `main_api_working.py`.

### 3. Run the server

```bash
python main_api_working.py
```

or, equivalently:

```bash
uvicorn main_api_working:app --host 0.0.0.0 --port 8000 --reload
```

The API will be live at `http://localhost:8000`, with interactive docs at
`http://localhost:8000/docs`.

### 4. Call it

```bash
curl -X POST http://localhost:8000/generate-video \
  -H "Content-Type: application/json" \
  -d @soft-story-postman-collection.txt
```

(or import your existing Postman collection — the request/response shape
is unchanged aside from the additive `subtitle_srt_path` /
`subtitle_vtt_path` / `language` fields.)

### Unicode fonts for subtitles

Real Noto Sans fonts for Hindi, Marathi, Bengali, Tamil, Telugu, Malayalam,
Kannada, Gujarati, and Punjabi are already bundled in `assets/fonts/` — no
download needed. Bengali (and every other supported language) renders with
correct native-script glyphs out of the box, no square boxes.

If you ever need to swap a font, just replace the matching file in
`assets/fonts/` — `language_detector.py` picks it up automatically:

```
assets/fonts/NotoSansDevanagari-Regular.ttf   (Hindi, Marathi)
assets/fonts/NotoSansBengali-Regular.ttf
assets/fonts/NotoSansTamil-Regular.ttf
assets/fonts/NotoSansTelugu-Regular.ttf
assets/fonts/NotoSansMalayalam-Regular.ttf
assets/fonts/NotoSansKannada-Regular.ttf
assets/fonts/NotoSansGujarati-Regular.ttf
assets/fonts/NotoSansGurmukhi-Regular.ttf
```

`merge_fonts.py` is also included if you'd rather combine them into a single
`Multilingual-Regular.ttf` file.

## Response format

`POST /generate-video` response now additionally includes:

```json
{
  "message": "✅ Video created successfully",
  "video_path": "...",
  "thumbnail_path": "...",
  "subtitle_srt_path": "<request_id>.srt",
  "subtitle_vtt_path": "<request_id>.vtt",
  "language": "hi-IN"
}
```

(`video_path` / `thumbnail_path` / `message` fields are unchanged from
before.) SRT/VTT files are written to `uploads/subtitles/`.
