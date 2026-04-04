/**
 * useSession — AudioWorklet-based continuous audio streaming.
 *
 * Replaces the old cyclic MediaRecorder approach.
 * Uses AudioWorklet to stream raw Int16 PCM at 16kHz with zero gaps.
 *
 * Flow:
 * getUserMedia → AudioContext(16kHz) → AudioWorkletNode → Int16 PCM chunks
 *   → WebSocket binary → backend Vosk (streaming) → transcript + translation
 */

import { useCallback, useRef, useState } from "react";

interface SessionConfig {
  backendUrl: string;
  sessionId: string;
  targetLanguage: string;
  sourceLanguage: string;
}

export function useSession(config: SessionConfig) {
  const [isRecording, setIsRecording] = useState(false);
  const deviceWsRef   = useRef<WebSocket | null>(null);
  const audioCtxRef   = useRef<AudioContext | null>(null);
  const workletRef    = useRef<AudioWorkletNode | null>(null);
  const streamRef     = useRef<MediaStream | null>(null);

  const start = useCallback(async () => {
    try {
      // 1. Request microphone with echo/noise cancellation
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      streamRef.current = stream;

      // 2. Open device WebSocket
      const ws = new WebSocket(`${config.backendUrl}/ws/device`);
      deviceWsRef.current = ws;

      ws.binaryType = "arraybuffer";
      ws.onerror = (e) => console.error("[Device WS] error", e);
      ws.onclose = () => console.log("[Device WS] closed");

      ws.onopen = async () => {
        // Send session config first
        ws.send(JSON.stringify({
          sessionId:      config.sessionId,
          sourceLanguage: config.sourceLanguage,
          targetLanguage: config.targetLanguage,
          format:         "pcm_s16le_16k", // Raw PCM — no ffmpeg needed
        }));

        // 3. Create AudioContext at 16kHz (browser resamples automatically)
        const ctx = new AudioContext({ sampleRate: 16000 });
        audioCtxRef.current = ctx;

        // 4. Load AudioWorklet processor
        await ctx.audioWorklet.addModule("/audio-processor.js");

        // 5. Wire: mic → worklet
        const source  = ctx.createMediaStreamSource(stream);
        const worklet = new AudioWorkletNode(ctx, "audio-processor");
        workletRef.current = worklet;

        source.connect(worklet);
        worklet.connect(ctx.destination); // Required to keep worklet alive

        // 6. Forward µ-law chunks (or gate stats) to backend via WebSocket
        worklet.port.onmessage = (e: MessageEvent<ArrayBuffer | { type: string; sent: number; dropped: number; rms: number }>) => {
          // gate_stats are diagnostic objects, not audio — log and skip
          if (!(e.data instanceof ArrayBuffer)) {
            const s = e.data as { type: string; sent: number; dropped: number; rms: number };
            console.log(`[Noise gate] sent=${s.sent} dropped=${s.dropped} rms=${s.rms?.toFixed(4)}`);
            return;
          }
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(e.data);
          }
        };

        console.log("[AudioWorklet] streaming µ-law at 16kHz");
      };

      setIsRecording(true);
    } catch (err) {
      console.error("Microphone access denied or AudioWorklet failed", err);
      alert("Could not access microphone. Please allow microphone access and try again.");
    }
  }, [config]);

  const stop = useCallback(() => {
    // Disconnect worklet
    workletRef.current?.disconnect();
    workletRef.current = null;

    // Close AudioContext
    audioCtxRef.current?.close();
    audioCtxRef.current = null;

    // Stop mic tracks
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;

    // Send stop signal — small delay to flush any in-flight PCM
    const ws = deviceWsRef.current;
    setTimeout(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "stop" }));
        setTimeout(() => ws.close(), 300);
      }
    }, 500);

    setIsRecording(false);
  }, []);

  return { start, stop, isRecording };
}
