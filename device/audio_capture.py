"""
Glasses Device Audio Capture Client
Captures mic audio via PyAudio and streams to the backend via WebSocket.

Usage:
    python audio_capture.py --backend ws://localhost:8080 --lang Spanish --session my-session-id
"""

import argparse
import asyncio
import json
import logging
import struct
import uuid
import wave
import io
from typing import Optional

import pyaudio
import websockets

# ─── Constants ────────────────────────────────────────────────────────────────
SAMPLE_RATE = 16_000        # Hz — optimal for speech recognition
CHANNELS = 1                # Mono
FORMAT = pyaudio.paInt16    # LINEAR16
CHUNK_SIZE = 1024           # Frames per buffer read
CHUNK_DURATION_SEC = 4      # Send a chunk every N seconds
FRAMES_PER_CHUNK = SAMPLE_RATE * CHUNK_DURATION_SEC  # Total frames per chunk

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def frames_to_wav_bytes(frames: list[bytes], sample_rate: int = SAMPLE_RATE) -> bytes:
    """Pack raw PCM frames into an in-memory WAV file (LINEAR16)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)  # 16-bit = 2 bytes
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(frames))
    return buf.getvalue()


async def stream_audio(backend_url: str, target_language: str, session_id: str) -> None:
    """
    Open the mic and stream audio to the backend WebSocket in WAV chunks.

    Args:
        backend_url: WebSocket URL of the backend device endpoint.
        target_language: Full language name for translation, e.g. "Spanish".
        session_id: Unique identifier for this recording session.
    """
    pa = pyaudio.PyAudio()
    stream: Optional[pyaudio.Stream] = None

    try:
        # Open mic input stream
        stream = pa.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=SAMPLE_RATE,
            input=True,
            frames_per_buffer=CHUNK_SIZE,
        )
        logger.info(f"Microphone opened — {SAMPLE_RATE}Hz mono LINEAR16")

        async with websockets.connect(backend_url) as ws:
            logger.info(f"Connected to backend: {backend_url}")

            # Send session config as first message
            config = {
                "sessionId": session_id,
                "targetLanguage": target_language,
                "mimeType": "audio/wav",
            }
            await ws.send(json.dumps(config))
            logger.info(f"Session started — id={session_id}, lang={target_language}")

            logger.info("Recording… Press Ctrl+C to stop.")

            while True:
                frames: list[bytes] = []
                frames_collected = 0

                # Collect CHUNK_DURATION_SEC worth of audio
                while frames_collected < FRAMES_PER_CHUNK:
                    data = stream.read(CHUNK_SIZE, exception_on_overflow=False)
                    frames.append(data)
                    frames_collected += CHUNK_SIZE

                # Convert to WAV and send as binary
                wav_bytes = frames_to_wav_bytes(frames)
                await ws.send(wav_bytes)
                logger.info(f"Sent audio chunk: {len(wav_bytes)} bytes")

    except KeyboardInterrupt:
        logger.info("Stopping recording (Ctrl+C)…")
        if stream and stream.is_active():
            # Try to send stop signal before closing
            try:
                async with websockets.connect(backend_url) as ws:
                    await ws.send(json.dumps({"type": "stop"}))
            except Exception:
                pass

    except websockets.exceptions.ConnectionClosedError as e:
        logger.error(f"WebSocket connection closed unexpectedly: {e}")

    finally:
        if stream:
            stream.stop_stream()
            stream.close()
        pa.terminate()
        logger.info("Mic closed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Glasses device audio capture client")
    parser.add_argument(
        "--backend",
        default="ws://localhost:8080/ws/device",
        help="Backend WebSocket URL (default: ws://localhost:8080/ws/device)",
    )
    parser.add_argument(
        "--lang",
        default="Spanish",
        help="Target translation language (default: Spanish)",
    )
    parser.add_argument(
        "--session",
        default=str(uuid.uuid4()),
        help="Session ID (default: auto-generated UUID)",
    )
    args = parser.parse_args()

    logger.info(f"Starting audio capture client")
    logger.info(f"  Backend : {args.backend}")
    logger.info(f"  Language: {args.lang}")
    logger.info(f"  Session : {args.session}")

    asyncio.run(
        stream_audio(
            backend_url=args.backend,
            target_language=args.lang,
            session_id=args.session,
        )
    )


if __name__ == "__main__":
    main()
