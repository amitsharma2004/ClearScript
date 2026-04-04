/**
 * useWebSocket — manages the UI WebSocket connection to the backend.
 * Subscribes to transcript, translation, status, and error events.
 */

import { useCallback, useEffect, useRef } from "react";

export interface TranscriptEvent {
  type: "transcript" | "translation" | "partial_translation" | "status" | "error" | "pong";
  text?: string;
  detectedLanguage?: string;
  targetLanguage?: string;
  isFinal?: boolean;
  sessionId?: string;
  timestamp?: number;
  status?: string;
  message?: string;
}

type EventHandler = (event: TranscriptEvent) => void;

export function useWebSocket(
  backendUrl: string,
  sessionId: string,
  onEvent: EventHandler
) {
  const wsRef = useRef<WebSocket | null>(null);
  const pingRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const reconnectRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const destroyedRef = useRef(false);

  const connect = useCallback(() => {
    if (destroyedRef.current) return;

    const url = `${backendUrl}/ws/ui?sessionId=${sessionId}`;
    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.onopen = () => {
      console.log("[UI WS] connected");
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
      // Heartbeat ping every 20s to keep connection alive through proxy
      pingRef.current = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 20_000);
    };

    ws.onmessage = (e) => {
      try {
        const event: TranscriptEvent = JSON.parse(e.data);
        onEvent(event);
      } catch {
        console.warn("[UI WS] unparseable message", e.data);
      }
    };

    ws.onclose = () => {
      console.log("[UI WS] closed — reconnecting in 2s…");
      if (pingRef.current) clearInterval(pingRef.current);
      // Auto-reconnect after 2 seconds
      if (!destroyedRef.current) {
        reconnectRef.current = setTimeout(connect, 2_000);
      }
    };

    ws.onerror = () => {
      // onclose will fire after onerror and handle reconnect
      ws.close();
    };
  }, [backendUrl, sessionId, onEvent]);

  useEffect(() => {
    destroyedRef.current = false;
    connect();
    return () => {
      destroyedRef.current = true;
      if (pingRef.current) clearInterval(pingRef.current);
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
      wsRef.current?.close();
    };
  }, [connect]);

  return wsRef;
}
