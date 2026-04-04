"""
ClearScript Backend v1.8.0

Three fully decoupled pipelines (zero coupling):

  Pipeline 1 — Audio capture:
    AudioWorklet (browser):
      - Noise gate: RMS < -20 dBFS chunks are dropped (silence skipped)
      - µ-law (G.711) encode: Float32 → Uint8 (halves WebSocket payload)
    WebSocket binary → asyncio.Queue (never blocks receive loop)
    Backend: µ-law decode Uint8 → Int16 PCM before Vosk

  Pipeline 2 — Transcription (< 500ms):
    Queue → Vosk in thread pool → partial/final transcript → broadcast immediately

  Pipeline 3 — Translation (< 1500ms):
    On EVERY new partial/final text → asyncio.create_task(mymemory_translate)
    Uses MyMemory free REST API — no API key, no quota limits.
    Never waits for transcription. Emits partial_translation / translation events.
"""

import asyncio
import json
import logging
import os
import struct
import time
import uuid
from typing import Dict, Set

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from vosk import Model, KaldiRecognizer, SetLogLevel

load_dotenv()
SetLogLevel(-1)  # Silence Vosk internal logs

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

# ─── µ-law (G.711) decode — Uint8 → Int16 PCM ────────────────────────────────

_MULAW_TABLE: list[int] = []

def _build_mulaw_table() -> None:
    """Pre-compute the 256-entry µ-law → linear PCM lookup table (G.711)."""
    for i in range(256):
        b = (~i) & 0xFF
        sign = -1 if (b & 0x80) else 1
        exp  = (b >> 4) & 0x07
        mant = b & 0x0F
        x    = ((0x21 | (mant << 1)) << exp) - 33
        _MULAW_TABLE.append(sign * x)

_build_mulaw_table()


def mulaw_to_pcm16(data: bytes) -> bytes:
    """
    Decode µ-law encoded bytes (Uint8) → raw Int16 PCM bytes.
    Each input byte produces one 16-bit signed LE sample.
    """
    samples = [_MULAW_TABLE[b] for b in data]
    return struct.pack(f"<{len(samples)}h", *samples)


# ─── MyMemory translation (free, no API key required) ─────────────────────────
MYMEMORY_URL = "https://api.mymemory.translated.net/get"

# Map display language names → BCP-47 codes for MyMemory langpair
LANG_CODE: Dict[str, str] = {
    "Hindi":      "hi",
    "English":    "en",
    "Spanish":    "es",
    "French":     "fr",
    "German":     "de",
    "Arabic":     "ar",
    "Tamil":      "ta",
    "Telugu":     "te",
    "Bengali":    "bn",
    "Urdu":       "ur",
    "Portuguese": "pt",
    "Russian":    "ru",
    "Japanese":   "ja",
    "Chinese":    "zh",
    "Korean":     "ko",
    "Italian":    "it",
}

# ─── Vosk models ──────────────────────────────────────────────────────────────
BASE_DIR       = os.path.dirname(__file__)
MODELS_DIR     = os.path.join(BASE_DIR, "models")
SAMPLE_RATE    = 16000

VOSK_MODEL_MAP: Dict[str, str] = {
    "Hindi":   "vosk-model-small-hi-0.22",
    "English": "vosk-model-small-en-us-0.15",
}

_vosk_models: Dict[str, Model] = {}


def _load_vosk_models() -> None:
    for lang, folder in VOSK_MODEL_MAP.items():
        path = os.path.join(MODELS_DIR, folder)
        if os.path.isdir(path):
            logger.info(f"Loading Vosk model: {lang} ← {folder}")
            _vosk_models[lang] = Model(path)
            logger.info(f"Vosk model ready: {lang}")
        else:
            logger.warning(f"Vosk model not found at: {path}")


# ─── App ──────────────────────────────────────────────────────────────────────
app = FastAPI(title="ClearScript Backend", version="1.8.0")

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
    logger.info("All Vosk models loaded — ready.")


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


# ─── MyMemory: Translation (async background task) ────────────────────────────

async def translate_and_broadcast(
    transcript: str,
    source_language: str,
    target_language: str,
    session_id: str,
    is_final: bool = True,
    t_start: float | None = None,
) -> None:
    """
    Translate via MyMemory free REST API and push result to UI.

    Pipeline 3 — fully decoupled from transcription pipeline.
    Fires as asyncio.create_task() — NEVER blocks transcript display.
    - is_final=False → emits {type: "partial_translation"} (live right-panel)
    - is_final=True  → emits {type: "translation"}  (final appended line)
    """
    if not transcript.strip():
        return

    event_type = "translation" if is_final else "partial_translation"

    if source_language.lower() == target_language.lower():
        # Same language — echo directly, skip HTTP call
        await broadcast_to_ui(session_id, {
            "type": event_type,
            "text": transcript,
            "targetLanguage": target_language,
            "isFinal": is_final,
            "sessionId": session_id,
            "timestamp": time.time(),
        })
        return

    src_code = LANG_CODE.get(source_language, "en")
    tgt_code = LANG_CODE.get(target_language, "hi")
    langpair = f"{src_code}|{tgt_code}"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                MYMEMORY_URL,
                params={"q": transcript, "langpair": langpair},
            )
            data = resp.json()

        translation = (
            data.get("responseData", {}).get("translatedText", "").strip()
        )
        # MyMemory returns error strings like "PLEASE SELECT TWO DISTINCT LANGUAGES"
        if translation and not translation.upper().startswith("PLEASE"):
            if t_start is not None:
                lat_ms = (time.time() - t_start) * 1000
                label  = "final" if is_final else "partial"
                logger.info(
                    f"[LATENCY] Translation ({label}): "
                    f"transcript→translation={lat_ms:.0f}ms"
                )
            await broadcast_to_ui(session_id, {
                "type": event_type,
                "text": translation,
                "targetLanguage": target_language,
                "isFinal": is_final,
                "sessionId": session_id,
                "timestamp": time.time(),
            })
        else:
            logger.warning(f"MyMemory returned no translation: {data.get('responseStatus')}")

    except Exception as e:
        logger.error(f"MyMemory translation error: {e}")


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
    Receives continuous raw PCM Int16 audio from the AudioWorklet frontend.

    First text message (JSON config):
    {
      "sessionId": "...",
      "sourceLanguage": "Hindi",
      "targetLanguage": "English",
      "format": "pcm_s16le_16k"
    }
    Subsequent binary messages: raw Int16 PCM at 16kHz mono.
    Text { "type": "stop" } ends the session.
    """
    await websocket.accept()

    init_raw = await websocket.receive_text()
    config          = json.loads(init_raw)
    session_id      = config.get("sessionId", str(uuid.uuid4()))
    source_language = config.get("sourceLanguage", "English")
    target_language = config.get("targetLanguage", "English")

    logger.info(
        f"Device connected — session={session_id}, "
        f"source={source_language}, target={target_language}"
    )

    # Resolve Vosk model (fallback to English if language not available)
    model = _vosk_models.get(source_language) or _vosk_models.get("English")
    if not model:
        logger.error("No Vosk model available — closing connection")
        await websocket.close()
        return

    # Create a PERSISTENT recognizer for this session — streaming!
    rec = KaldiRecognizer(model, SAMPLE_RATE)
    rec.SetWords(False)  # Disable per-word timestamps for speed

    full_transcript: list[str] = []
    full_translation: list[str] = []
    last_partial             = ""
    last_translated_partial  = ""          # last partial text sent to Gemini
    last_translation_time    = 0.0         # wall-clock of last Gemini partial call
    PARTIAL_TRANSLATION_DEBOUNCE = 1.5     # seconds — min gap between partial Gemini calls
    PARTIAL_MIN_CHARS            = 5       # skip very short partials
    translation_tasks: set[asyncio.Task] = set()

    await broadcast_to_ui(
        session_id,
        {"type": "status", "status": "recording", "sessionId": session_id},
    )

    def _vosk_accept(pcm_bytes: bytes):
        """Run Vosk AcceptWaveform synchronously (CPU-bound)."""
        is_final = rec.AcceptWaveform(pcm_bytes)
        if is_final:
            return True, json.loads(rec.Result()).get("text", "").strip()
        else:
            return False, json.loads(rec.PartialResult()).get("partial", "").strip()

    # ── Decouple reception from processing via asyncio.Queue ─────────────────
    # Receive loop puts chunks in immediately; process loop drains without
    # blocking the receive loop on CPU-bound Vosk work.
    audio_queue: asyncio.Queue = asyncio.Queue()
    _STOP = object()  # sentinel
    loop = asyncio.get_event_loop()

    async def _receive_loop() -> None:
        """Never blocks on Vosk — just enqueues raw bytes."""
        try:
            while True:
                msg = await websocket.receive()
                # Starlette sends {"type": "websocket.disconnect"} on close
                if msg.get("type") == "websocket.disconnect":
                    logger.info(f"Device disconnected (disconnect msg) — session={session_id}")
                    await audio_queue.put(_STOP)
                    break
                if "bytes" in msg and msg["bytes"]:
                    # Decode µ-law Uint8 → Int16 PCM before queuing for Vosk
                    pcm16 = mulaw_to_pcm16(msg["bytes"])
                    await audio_queue.put((time.perf_counter(), pcm16))
                elif "text" in msg and msg["text"]:
                    try:
                        if json.loads(msg["text"]).get("type") == "stop":
                            logger.info(f"Stop signal — session={session_id}")
                            await audio_queue.put(_STOP)
                            break
                    except (json.JSONDecodeError, AttributeError):
                        pass
        except (WebSocketDisconnect, RuntimeError):
            logger.info(f"Device disconnected — session={session_id}")
            await audio_queue.put(_STOP)

    async def _process_loop() -> None:
        """
        Pipeline 2 (Transcription) + fires Pipeline 3 (Translation) as tasks.
        Zero coupling: transcript is broadcast BEFORE translation is even requested.
        """
        nonlocal last_partial, last_translated_partial, last_translation_time
        while True:
            item = await audio_queue.get()

            if item is _STOP:
                # Flush remaining audio from Vosk's internal buffer
                final_text = json.loads(rec.FinalResult()).get("text", "").strip()
                if final_text:
                    full_transcript.append(final_text)
                    await broadcast_to_ui(session_id, {
                        "type": "transcript",
                        "text": final_text,
                        "detectedLanguage": source_language,
                        "isFinal": True,
                        "sessionId": session_id,
                        "timestamp": time.time(),
                    })
                    # Pipeline 3: final translation
                    task = asyncio.create_task(
                        translate_and_broadcast(
                            final_text, source_language, target_language, session_id,
                            is_final=True, t_start=time.time(),
                        )
                    )
                    translation_tasks.add(task)
                    task.add_done_callback(translation_tasks.discard)
                break

            # Unpack chunk with its receive timestamp (stamped in _receive_loop)
            t_received, chunk = item

            # CPU-bound Vosk work runs in thread pool — event loop stays free
            t_vosk_start = time.perf_counter()
            is_final, text = await loop.run_in_executor(None, _vosk_accept, chunk)
            t_vosk_done = time.perf_counter()

            if is_final and text:
                # ── Pipeline 2: broadcast final transcript immediately ────────
                last_partial = ""
                full_transcript.append(text)
                latency_ms = (time.perf_counter() - t_received) * 1000
                vosk_ms    = (t_vosk_done - t_vosk_start) * 1000
                logger.info(
                    f"[LATENCY] Final [{source_language}]: vosk={vosk_ms:.0f}ms "
                    f"chunk→broadcast={latency_ms:.0f}ms | {repr(text[:60])}"
                )
                await broadcast_to_ui(session_id, {
                    "type": "transcript",
                    "text": text,
                    "detectedLanguage": source_language,
                    "isFinal": True,
                    "sessionId": session_id,
                    "timestamp": time.time(),
                })
                # ── Pipeline 3: fire final translation — completely decoupled ─
                last_translated_partial = text
                last_translation_time   = time.time()
                task = asyncio.create_task(
                    translate_and_broadcast(
                        text, source_language, target_language, session_id,
                        is_final=True, t_start=time.time(),
                    )
                )
                translation_tasks.add(task)
                task.add_done_callback(translation_tasks.discard)

            elif not is_final and text and text != last_partial:
                # ── Pipeline 2: broadcast partial transcript immediately ──────
                last_partial = text
                latency_ms = (time.perf_counter() - t_received) * 1000
                logger.debug(
                    f"[LATENCY] Partial [{source_language}]: "
                    f"chunk→broadcast={latency_ms:.0f}ms"
                )
                await broadcast_to_ui(session_id, {
                    "type": "transcript",
                    "text": text,
                    "detectedLanguage": source_language,
                    "isFinal": False,
                    "sessionId": session_id,
                    "timestamp": time.time(),
                })
                # ── Pipeline 3: fire partial translation if debounce allows ──
                # Only translate if: text is long enough, text changed, and
                # enough time has passed since last Gemini call (rate-limit guard)
                now = time.time()
                if (
                    len(text) >= PARTIAL_MIN_CHARS
                    and text != last_translated_partial
                    and (now - last_translation_time) >= PARTIAL_TRANSLATION_DEBOUNCE
                ):
                    last_translated_partial = text
                    last_translation_time   = now
                    task = asyncio.create_task(
                        translate_and_broadcast(
                            text, source_language, target_language, session_id,
                            is_final=False, t_start=now,
                        )
                    )
                    translation_tasks.add(task)
                    task.add_done_callback(translation_tasks.discard)

    try:
        # Run both loops concurrently — receive never waits for Vosk
        await asyncio.gather(_receive_loop(), _process_loop())

    except WebSocketDisconnect:
        logger.info(f"Device disconnected — session={session_id}")

    finally:
        # Wait for pending translation tasks
        if translation_tasks:
            await asyncio.gather(*translation_tasks, return_exceptions=True)

        # Persist session to S3
        try:
            from storage_service import save_session_to_s3
            if full_transcript:
                key = save_session_to_s3(
                    session_id,
                    " ".join(full_transcript),
                    " ".join(full_translation),
                    target_language,
                )
                logger.info(f"Saved to S3: {key}")
        except Exception as e:
            logger.warning(f"S3 save skipped: {e}")

        await broadcast_to_ui(
            session_id,
            {"type": "status", "status": "completed", "sessionId": session_id},
        )


# ─── Health check ─────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "clearscript-backend",
        "version": "1.8.0",
        "vosk_models_loaded": list(_vosk_models.keys()),
    }


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
