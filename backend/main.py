"""
ClearScript Backend v1.3.0
Pipeline:
  Audio chunks (WebM/Opus) → ffmpeg (convert to PCM 16kHz) → Vosk (transcription, offline)
                            → Gemini 3 Flash (translation only)
                            → WebSocket → React UI

Vosk: fully offline, no billing, explicit language models (hi / en-us)
Gemini: translation only (text-to-text, fast)
"""

import asyncio
import io
import json
import logging
import os
import subprocess
import time
import uuid
from typing import Dict, Set

import static_ffmpeg
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import google.generativeai as genai
from vosk import Model, KaldiRecognizer, SetLogLevel

load_dotenv()

# Silence Vosk internal logs
SetLogLevel(-1)

# Ensure static ffmpeg binary is on PATH
static_ffmpeg.add_paths()

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(
            "/mnt/efs/spaces/2ccc3ddf-c58f-4d44-bfcb-9a000dfd9e49"
            "/f4a814fe-7af9-4326-92fc-98a299282f67/logs/backend.log"
        ),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)

# ─── Gemini (translation only) ────────────────────────────────────────────────
genai.configure(api_key=os.getenv("GEMINI_API_KEY", ""))
GEMINI_MODEL = "gemini-3-flash-preview"

# ─── Vosk model paths ─────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(__file__)
VOSK_MODELS_DIR = os.path.join(BASE_DIR, "models")

# Map language name → (model folder, vosk language tag)
VOSK_MODEL_MAP: Dict[str, str] = {
    "Hindi":   "vosk-model-small-hi-0.22",
    "English": "vosk-model-small-en-us-0.15",
}

# Preloaded Vosk models — loaded once at startup
_vosk_models: Dict[str, Model] = {}

SAMPLE_RATE = 16000   # Vosk requires 16kHz PCM


def _load_vosk_models() -> None:
    """Load all available Vosk models into memory at startup."""
    for lang, folder in VOSK_MODEL_MAP.items():
        path = os.path.join(VOSK_MODELS_DIR, folder)
        if os.path.isdir(path):
            logger.info(f"Loading Vosk model: {lang} ← {folder}")
            _vosk_models[lang] = Model(path)
            logger.info(f"Vosk model ready: {lang}")
        else:
            logger.warning(f"Vosk model not found: {path}")


# ─── App ──────────────────────────────────────────────────────────────────────
app = FastAPI(title="ClearScript Backend", version="1.3.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ui_connections: Dict[str, Set[WebSocket]] = {}


@app.on_event("startup")
async def startup_event() -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _load_vosk_models)
    logger.info("All Vosk models loaded.")


# ─── Helpers ──────────────────────────────────────────────────────────────────

async def broadcast_to_ui(session_id: str, message: dict) -> None:
    dead: Set[WebSocket] = set()
    for ws in ui_connections.get(session_id, set()).copy():
        try:
            await ws.send_text(json.dumps(message))
        except Exception:
            dead.add(ws)
    if dead and session_id in ui_connections:
        ui_connections[session_id] -= dead


# ─── Audio conversion: WebM/Opus → PCM 16kHz mono s16le ─────────────────────

def convert_webm_to_pcm(webm_data: bytes) -> bytes:
    """
    Convert WebM/Opus browser audio to raw PCM s16le at 16kHz mono.
    Uses ffmpeg (static binary — no system install required).
    """
    proc = subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", "pipe:0",
            "-ar", str(SAMPLE_RATE),
            "-ac", "1",
            "-f", "s16le",
            "pipe:1",
        ],
        input=webm_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed: {proc.stderr.decode()[:200]}")
    return proc.stdout


# ─── Vosk: Transcription (offline, no billing) ───────────────────────────────

def _transcribe_vosk_sync(pcm_data: bytes, language: str) -> str:
    """
    Transcribe raw PCM audio using Vosk KaldiRecognizer.
    Runs synchronously — call via run_in_executor.
    """
    # Fallback to English if model not loaded
    model = _vosk_models.get(language) or _vosk_models.get("English")
    if not model:
        raise RuntimeError("No Vosk model available")

    rec = KaldiRecognizer(model, SAMPLE_RATE)
    rec.SetWords(True)

    # Feed audio in 4KB chunks
    chunk_size = 4096
    for i in range(0, len(pcm_data), chunk_size):
        rec.AcceptWaveform(pcm_data[i : i + chunk_size])

    # Get final result
    result = json.loads(rec.FinalResult())
    return result.get("text", "").strip()


async def transcribe_audio(audio_data: bytes, source_language: str) -> str:
    """
    Full transcription pipeline:
    1. Convert WebM → PCM 16kHz via ffmpeg
    2. Transcribe with Vosk KaldiRecognizer
    """
    loop = asyncio.get_event_loop()

    # Step 1: Convert audio format (blocking I/O → thread pool)
    pcm_data = await loop.run_in_executor(None, convert_webm_to_pcm, audio_data)

    if not pcm_data:
        return ""

    # Step 2: Vosk transcription (CPU-bound → thread pool)
    transcript = await loop.run_in_executor(
        None, _transcribe_vosk_sync, pcm_data, source_language
    )

    logger.info(f"Vosk [{source_language}]: {repr(transcript[:80])}")
    return transcript


# ─── Gemini: Translation only ─────────────────────────────────────────────────

async def translate_with_gemini(
    transcript: str,
    source_language: str,
    target_language: str,
) -> str:
    """Translate transcript text using Gemini (text-only, fast)."""
    if not transcript.strip():
        return ""
    # No translation needed if same language
    if source_language.lower() == target_language.lower():
        return transcript
    try:
        model = genai.GenerativeModel(GEMINI_MODEL)
        prompt = (
            f"Translate this {source_language} text into {target_language}. "
            f"Return ONLY the translated text — no labels, no explanations:\n\n"
            f"{transcript}"
        )
        response = await model.generate_content_async(prompt)
        return response.text.strip()
    except Exception as e:
        logger.error(f"Gemini translation error: {e}")
        return ""


# ─── WebSocket: UI listener ───────────────────────────────────────────────────

@app.websocket("/ws/ui")
async def ui_ws(websocket: WebSocket) -> None:
    session_id = websocket.query_params.get("sessionId", str(uuid.uuid4()))
    await websocket.accept()
    ui_connections.setdefault(session_id, set()).add(websocket)
    logger.info(f"UI connected — session={session_id}")
    try:
        while True:
            raw = await websocket.receive_text()
            if json.loads(raw).get("type") == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        ui_connections.get(session_id, set()).discard(websocket)
        logger.info(f"UI disconnected — session={session_id}")


# ─── WebSocket: Device / Browser audio source ────────────────────────────────

@app.websocket("/ws/device")
async def device_ws(websocket: WebSocket) -> None:
    """
    First text message (JSON config):
    {
      "sessionId": "...",
      "sourceLanguage": "Hindi",
      "targetLanguage": "English",
      "mimeType": "audio/webm"
    }
    Subsequent binary messages: WebM/Opus audio chunks.
    Text { "type": "stop" } to end session.
    """
    await websocket.accept()

    init_raw = await websocket.receive_text()
    config = json.loads(init_raw)
    session_id      = config.get("sessionId", str(uuid.uuid4()))
    source_language = config.get("sourceLanguage", "English")
    target_language = config.get("targetLanguage", "English")

    logger.info(
        f"Device connected — session={session_id}, "
        f"source={source_language}, target={target_language}"
    )

    full_transcript: list[str] = []
    full_translation: list[str] = []

    await broadcast_to_ui(
        session_id,
        {"type": "status", "status": "recording", "sessionId": session_id},
    )

    async def handle_chunk(audio_chunk: bytes) -> None:
        ts = time.time()
        logger.info(f"Chunk — {len(audio_chunk)} bytes, session={session_id}")

        # Step 1: Vosk transcription (offline, explicit language)
        transcript = await transcribe_audio(audio_chunk, source_language)

        if not transcript:
            return

        full_transcript.append(transcript)

        # Step 2: Push transcript to UI immediately
        await broadcast_to_ui(session_id, {
            "type": "transcript",
            "text": transcript,
            "detectedLanguage": source_language,
            "isFinal": True,
            "sessionId": session_id,
            "timestamp": ts,
        })

        # Step 3: Gemini translation (text-only, fast)
        translation = await translate_with_gemini(
            transcript, source_language, target_language
        )

        if translation:
            full_translation.append(translation)
            await broadcast_to_ui(session_id, {
                "type": "translation",
                "text": translation,
                "targetLanguage": target_language,
                "isFinal": True,
                "sessionId": session_id,
                "timestamp": time.time(),
            })

    try:
        pending_tasks: set[asyncio.Task] = set()

        while True:
            msg = await websocket.receive()

            if "bytes" in msg and msg["bytes"]:
                task = asyncio.create_task(handle_chunk(msg["bytes"]))
                pending_tasks.add(task)
                task.add_done_callback(pending_tasks.discard)

            elif "text" in msg:
                if json.loads(msg["text"]).get("type") == "stop":
                    logger.info(f"Stop — session={session_id}")
                    break

    except WebSocketDisconnect:
        logger.info(f"Device disconnected — session={session_id}")

    finally:
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

        try:
            from storage_service import save_session_to_s3
            if full_transcript:
                key = save_session_to_s3(
                    session_id,
                    " ".join(full_transcript),
                    " ".join(full_translation),
                    target_language,
                )
                logger.info(f"Session saved → S3: {key}")
        except Exception as e:
            logger.warning(f"S3 save skipped: {e}")

        await broadcast_to_ui(
            session_id,
            {"type": "status", "status": "completed", "sessionId": session_id},
        )


# ─── Health check ─────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    loaded = list(_vosk_models.keys())
    return {
        "status": "ok",
        "service": "clearscript-backend",
        "version": "1.3.0",
        "vosk_models_loaded": loaded,
    }


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
