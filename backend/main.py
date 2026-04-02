"""
ClearScript Backend v1.2.0
Pipeline:
  Audio chunks (WebM) → Google STT (transcription, explicit language code)
                       → Gemini 3 Flash (translation only)
                       → WebSocket → React UI

Google STT handles language-accurate transcription.
Gemini handles translation only — faster, no audio processing overhead.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Dict, Set

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from google.cloud import speech
import google.generativeai as genai

load_dotenv()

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

# ─── Language code map: human-readable → BCP-47 for Google STT ───────────────
LANGUAGE_CODES: Dict[str, str] = {
    "Hindi":              "hi-IN",
    "English":            "en-US",
    "Spanish":            "es-ES",
    "French":             "fr-FR",
    "German":             "de-DE",
    "Italian":            "it-IT",
    "Portuguese":         "pt-BR",
    "Chinese (Simplified)": "zh-CN",
    "Japanese":           "ja-JP",
    "Korean":             "ko-KR",
    "Arabic":             "ar-SA",
    "Russian":            "ru-RU",
    "Dutch":              "nl-NL",
    "Turkish":            "tr-TR",
    "Bengali":            "bn-BD",
    "Urdu":               "ur-PK",
    "Tamil":              "ta-IN",
    "Telugu":             "te-IN",
}

# ─── App ──────────────────────────────────────────────────────────────────────
app = FastAPI(title="ClearScript Backend", version="1.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# session_id → active UI WebSocket connections
ui_connections: Dict[str, Set[WebSocket]] = {}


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


def get_language_code(language_name: str) -> str:
    """Map human-readable language name to BCP-47 code for Google STT."""
    return LANGUAGE_CODES.get(language_name, "en-US")


# ─── Google STT: Transcription ────────────────────────────────────────────────

async def transcribe_with_google_stt(
    audio_data: bytes,
    source_language: str,
) -> str:
    """
    Transcribe audio using Google Speech-to-Text with explicit BCP-47 language code.
    Runs in thread pool to avoid blocking the async event loop.
    Falls back to Gemini transcription if STT API is unavailable.

    Returns the transcript string, or empty string if no speech detected.
    """
    language_code = get_language_code(source_language)

    def _stt_sync() -> str:
        client = speech.SpeechClient()

        recognition_config = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.WEBM_OPUS,
            sample_rate_hertz=48000,      # WebM/Opus from browser is 48kHz
            language_code=language_code,
            enable_automatic_punctuation=True,
            model="latest_long",          # Best accuracy for conversational speech
        )

        audio = speech.RecognitionAudio(content=audio_data)
        response = client.recognize(config=recognition_config, audio=audio)
        if response.results:
            return " ".join(
                result.alternatives[0].transcript
                for result in response.results
                if result.alternatives
            ).strip()
        return ""

    try:
        loop = asyncio.get_event_loop()
        transcript = await loop.run_in_executor(None, _stt_sync)
        logger.info(f"STT [{language_code}]: {repr(transcript[:80])}")
        return transcript
    except Exception as e:
        logger.warning(f"Google STT unavailable ({e}), falling back to Gemini…")
        return await _transcribe_gemini_fallback(audio_data, source_language)


async def _transcribe_gemini_fallback(
    audio_data: bytes,
    source_language: str,
    mime_type: str = "audio/webm",
) -> str:
    """
    Fallback transcription via Gemini when Google STT API is not enabled.
    Removed once STT API is activated on the GCP project.
    """
    import base64
    try:
        model = genai.GenerativeModel(GEMINI_MODEL)
        audio_b64 = base64.b64encode(audio_data).decode()
        prompt = (
            f"Transcribe the speech in this audio. "
            f"The speaker is speaking in {source_language}. "
            f"Write the transcription exactly as spoken in {source_language}. "
            f"If only silence or noise, return: [silence] "
            f"Return ONLY the transcribed text."
        )
        response = await model.generate_content_async(
            [{"mime_type": mime_type, "data": audio_b64}, prompt]
        )
        text = response.text.strip()
        if text.lower() in {"[silence]", "[no speech]", "[inaudible]", ""}:
            return ""
        logger.info(f"Gemini fallback STT [{source_language}]: {repr(text[:80])}")
        return text
    except Exception as e:
        logger.error(f"Gemini fallback STT error: {e}")
        return ""


# ─── Gemini: Translation only ─────────────────────────────────────────────────

async def translate_with_gemini(
    transcript: str,
    source_language: str,
    target_language: str,
) -> str:
    """
    Translate transcript text using Gemini (text-only, no audio).
    Fast and focused — Gemini is used only for translation here.
    """
    if not transcript.strip():
        return ""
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
    Receives audio chunks from device/browser.

    First text message (JSON config):
    {
      "sessionId": "...",
      "sourceLanguage": "Hindi",
      "targetLanguage": "English",
      "mimeType": "audio/webm"
    }
    Subsequent binary messages: WebM audio chunks.
    Text { "type": "stop" } to end session.
    """
    await websocket.accept()

    init_raw = await websocket.receive_text()
    config = json.loads(init_raw)
    session_id    = config.get("sessionId", str(uuid.uuid4()))
    source_language = config.get("sourceLanguage", "English")
    target_language = config.get("targetLanguage", "English")

    logger.info(
        f"Device connected — session={session_id}, "
        f"source={source_language} ({get_language_code(source_language)}), "
        f"target={target_language}"
    )

    full_transcript: list[str] = []
    full_translation: list[str] = []

    await broadcast_to_ui(
        session_id,
        {"type": "status", "status": "recording", "sessionId": session_id},
    )

    async def handle_chunk(audio_chunk: bytes) -> None:
        """
        Per-chunk pipeline:
        1. Google STT → transcript (explicit language code, accurate)
        2. Push transcript to UI immediately
        3. Gemini translation (text-only, fast)
        4. Push translation to UI
        """
        ts = time.time()
        logger.info(f"Chunk received — {len(audio_chunk)} bytes, session={session_id}")

        # Step 1: Google STT transcription (language-accurate)
        transcript = await transcribe_with_google_stt(audio_chunk, source_language)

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

        # Step 3: Gemini translation (text-only — fast)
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
                    logger.info(f"Stop signal — session={session_id}")
                    break

    except WebSocketDisconnect:
        logger.info(f"Device disconnected — session={session_id}")

    finally:
        # Wait for in-flight tasks
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

        # Persist to S3 (best-effort)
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
    return {"status": "ok", "service": "clearscript-backend", "version": "1.2.0"}


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
