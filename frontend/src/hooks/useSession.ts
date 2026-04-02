/**
 * useSession — manages audio capture and streaming to the backend device WebSocket.
 * Captures browser mic via MediaRecorder in 2-second intervals and sends each
 * completed chunk as a binary WebSocket message.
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
  const deviceWsRef = useRef<WebSocket | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recorderIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const activeRecorderRef = useRef<MediaRecorder | null>(null);

  /** Start a fresh 2-second MediaRecorder cycle and send the blob when done. */
  const startCycle = useCallback(
    (stream: MediaStream, ws: WebSocket) => {
      const chunks: BlobPart[] = [];

      // Prefer webm/opus; fall back gracefully
      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";

      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : {});
      activeRecorderRef.current = recorder;

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data);
      };

      recorder.onstop = () => {
        if (ws.readyState === WebSocket.OPEN && chunks.length > 0) {
          const blob = new Blob(chunks, { type: mimeType || "audio/webm" });
          blob.arrayBuffer().then((buf) => {
            if (ws.readyState === WebSocket.OPEN) ws.send(buf);
          });
        }
      };

      recorder.start();

      // Stop after 2 seconds to produce a complete, valid webm file
      setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 2_000);
    },
    []
  );

  const start = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          sampleRate: 16_000,
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      streamRef.current = stream;

      const wsUrl = `${config.backendUrl}/ws/device`;
      const ws = new WebSocket(wsUrl);
      deviceWsRef.current = ws;

      ws.onopen = () => {
        // Send session config as the first message (includes source language)
        ws.send(
          JSON.stringify({
            sessionId: config.sessionId,
            targetLanguage: config.targetLanguage,
            sourceLanguage: config.sourceLanguage,
            mimeType: "audio/webm",
          })
        );

        // Start first recording cycle immediately, then repeat every 2s
        startCycle(stream, ws);
        recorderIntervalRef.current = setInterval(
          () => startCycle(stream, ws),
          2_000
        );
      };

      ws.onerror = (e) => console.error("[Device WS] error", e);
      ws.onclose = () => console.log("[Device WS] closed");

      setIsRecording(true);
    } catch (err) {
      console.error("Microphone access denied or unavailable", err);
      alert(
        "Could not access microphone. Please allow microphone access and try again."
      );
    }
  }, [config, startCycle]);

  const stop = useCallback(() => {
    // Stop the recording interval
    if (recorderIntervalRef.current) {
      clearInterval(recorderIntervalRef.current);
      recorderIntervalRef.current = null;
    }

    // Stop active recorder — this fires onstop which sends the last audio chunk asynchronously
    if (
      activeRecorderRef.current &&
      activeRecorderRef.current.state === "recording"
    ) {
      activeRecorderRef.current.stop();
    }

    // Stop all mic tracks
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;

    // Delay stop signal by 2500ms to guarantee the last audio chunk's
    // blob.arrayBuffer() resolves and is sent BEFORE the stop signal
    const ws = deviceWsRef.current;
    setTimeout(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "stop" }));
        setTimeout(() => ws.close(), 500);
      }
    }, 2500);

    setIsRecording(false);
  }, []);

  return { start, stop, isRecording };
}
