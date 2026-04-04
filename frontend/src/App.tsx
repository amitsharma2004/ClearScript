/**
 * App — Root component for ClearScript.
 *
 * Flow:
 * 1. User selects speaking language (source) + target translation language
 * 2. User clicks "Start Recording" → browser mic captured via MediaRecorder
 * 3. Audio chunks (2s each) sent to backend /ws/device with source language hint
 * 4. Backend → Gemini transcribes (source lang) → pushes transcript immediately
 * 5. Backend → Gemini translates → pushes translation
 * 6. UI renders both panels in real-time
 */

import React, { useCallback, useState } from "react";
import { LanguageSelector } from "./components/LanguageSelector";
import { SourceLanguageSelector } from "./components/SourceLanguageSelector";
import { RecordButton } from "./components/RecordButton";
import { TranscriptPanel } from "./components/TranscriptPanel";
import { useWebSocket, TranscriptEvent } from "./hooks/useWebSocket";
import { useSession } from "./hooks/useSession";

// ── Backend URL ────────────────────────────────────────────────────────────────
const BACKEND_WS =
  (import.meta.env.VITE_BACKEND_WS as string | undefined) ||
  `ws://${window.location.hostname}:8080`;

// ── Types ──────────────────────────────────────────────────────────────────────
interface TextLine {
  text: string;
  detectedLanguage?: string;
  timestamp: number;
}

// Stable session ID for the lifetime of the page
const SESSION_ID = crypto.randomUUID();

// ── App ────────────────────────────────────────────────────────────────────────
export default function App() {
  const [sourceLanguage, setSourceLanguage] = useState("Hindi");
  const [targetLanguage, setTargetLanguage] = useState("English");
  const [transcriptLines, setTranscriptLines] = useState<TextLine[]>([]);
  const [translationLines, setTranslationLines] = useState<TextLine[]>([]);
  const [partialText, setPartialText] = useState<string>("");         // live Vosk partial
  const [partialTranslation, setPartialTranslation] = useState<string>(""); // live Gemini partial
  const [status, setStatus] = useState<"idle" | "recording" | "processing" | "completed">("idle");
  const [error, setError] = useState<string | null>(null);

  // ── Event handler from UI WebSocket ──────────────────────────────────────────
  const handleEvent = useCallback((event: TranscriptEvent) => {
    switch (event.type) {
      case "transcript":
        if (event.text) {
          if (event.isFinal) {
            // Final result: append to transcript list, clear partial
            setPartialText("");
            setTranscriptLines((prev) => [
              ...prev,
              {
                text: event.text!,
                detectedLanguage: event.detectedLanguage,
                timestamp: event.timestamp ?? Date.now(),
              },
            ]);
          } else {
            // Interim: update the live partial display
            setPartialText(event.text!);
          }
        }
        break;

      // Pipeline 3 — final translation: append line, clear partial
      case "translation":
        if (event.text) {
          setPartialTranslation("");
          setTranslationLines((prev) => [
            ...prev,
            {
              text: event.text!,
              timestamp: event.timestamp ?? Date.now(),
            },
          ]);
        }
        break;

      // Pipeline 3 — live partial translation: update right panel in real-time
      case "partial_translation":
        if (event.text) {
          setPartialTranslation(event.text);
        }
        break;

      case "status":
        if (event.status === "recording") setStatus("recording");
        else if (event.status === "completed") setStatus("completed");
        break;

      case "error":
        setError(event.message || "An error occurred");
        setStatus("idle");
        break;
    }
  }, []);

  // ── WebSocket to receive events from backend ──────────────────────────────────
  useWebSocket(BACKEND_WS, SESSION_ID, handleEvent);

  // ── Session (audio capture → backend) ────────────────────────────────────────
  const session = useSession({
    backendUrl: BACKEND_WS,
    sessionId: SESSION_ID,
    targetLanguage,
    sourceLanguage,
  });

  const handleStart = () => {
    setTranscriptLines([]);
    setTranslationLines([]);
    setPartialText("");
    setPartialTranslation("");
    setError(null);
    setStatus("processing");
    session.start();
  };

  const handleStop = () => {
    session.stop();
    setStatus("idle");
  };

  // ─────────────────────────────────────────────────────────────────────────────
  return (
    <div
      style={{
        minHeight: "100vh",
        background: "linear-gradient(135deg, #020617 0%, #0f172a 50%, #1e1b4b 100%)",
        fontFamily: "Inter, -apple-system, sans-serif",
        color: "#e2e8f0",
        display: "flex",
        flexDirection: "column",
      }}
    >
      {/* ── Header ── */}
      <header
        style={{
          padding: "24px 40px",
          borderBottom: "1px solid #1e293b",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          backdropFilter: "blur(10px)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <div
            style={{
              width: "36px",
              height: "36px",
              borderRadius: "10px",
              background: "linear-gradient(135deg, #6366f1, #818cf8)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "18px",
            }}
          >
            🎙️
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: "18px", fontWeight: 700, color: "#f1f5f9" }}>
              ClearScript
            </h1>
            <p style={{ margin: 0, fontSize: "12px", color: "#64748b" }}>
              Real-time voice transcription + translation
            </p>
          </div>
        </div>

        {/* Status badge */}
        <StatusBadge status={status} />
      </header>

      {/* ── Controls bar ── */}
      <div
        style={{
          padding: "24px 40px",
          display: "flex",
          alignItems: "flex-end",
          gap: "24px",
          flexWrap: "wrap",
          borderBottom: "1px solid #1e293b",
          background: "#0f172a88",
        }}
      >
        {/* Speaking language — fixes language detection accuracy */}
        <SourceLanguageSelector
          value={sourceLanguage}
          onChange={setSourceLanguage}
          disabled={session.isRecording}
        />

        {/* Arrow divider */}
        <span style={{ fontSize: "20px", color: "#334155", paddingBottom: "10px" }}>→</span>

        {/* Target translation language */}
        <LanguageSelector
          value={targetLanguage}
          onChange={setTargetLanguage}
          disabled={session.isRecording}
        />

        <RecordButton
          isRecording={session.isRecording}
          onStart={handleStart}
          onStop={handleStop}
        />

        {/* Recording pulse indicator */}
        {session.isRecording && (
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span
              style={{
                width: "8px",
                height: "8px",
                borderRadius: "50%",
                background: "#ef4444",
                display: "inline-block",
                animation: "pulse 1s infinite",
              }}
            />
            <span style={{ fontSize: "13px", color: "#94a3b8" }}>
              Recording — streaming live to Vosk
            </span>
          </div>
        )}
      </div>

      {/* ── Error banner ── */}
      {error && (
        <div
          style={{
            margin: "16px 40px 0",
            padding: "12px 16px",
            background: "#450a0a",
            border: "1px solid #ef4444",
            borderRadius: "8px",
            color: "#fca5a5",
            fontSize: "13px",
          }}
        >
          ⚠️ {error}
        </div>
      )}

      {/* ── Dual panels ── */}
      <main
        style={{
          flex: 1,
          display: "flex",
          gap: "20px",
          padding: "24px 40px",
          minHeight: 0,
        }}
      >
        <TranscriptPanel
          lines={transcriptLines}
          title={`Transcript (${sourceLanguage})`}
          accent="#6366f1"
          partialText={partialText}
        />
        <TranscriptPanel
          lines={translationLines}
          title={`Translation → ${targetLanguage}`}
          accent="#10b981"
          partialText={partialTranslation}
        />
      </main>

      {/* ── Footer ── */}
      <footer
        style={{
          padding: "12px 40px",
          borderTop: "1px solid #1e293b",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
        }}
      >
        <span style={{ fontSize: "11px", color: "#334155" }}>
          Session: {SESSION_ID.slice(0, 8)}...
        </span>
        <span style={{ fontSize: "11px", color: "#334155" }}>
          Powered by Gemini 3 Flash
        </span>
      </footer>

      <style>{`
        @keyframes pulse {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.3; }
        }
        * { box-sizing: border-box; }
        body { margin: 0; }
        ::-webkit-scrollbar { width: 6px; }
        ::-webkit-scrollbar-track { background: #0f172a; }
        ::-webkit-scrollbar-thumb { background: #334155; border-radius: 3px; }
      `}</style>
    </div>
  );
}

// ── Status Badge ───────────────────────────────────────────────────────────────
function StatusBadge({ status }: { status: string }) {
  const cfg: Record<string, { label: string; color: string; bg: string }> = {
    idle:       { label: "Idle",         color: "#64748b", bg: "#1e293b" },
    processing: { label: "Connecting…",  color: "#f59e0b", bg: "#451a03" },
    recording:  { label: "● Recording",  color: "#ef4444", bg: "#450a0a" },
    completed:  { label: "✓ Done",       color: "#10b981", bg: "#052e16" },
  };
  const { label, color, bg } = cfg[status] ?? cfg.idle;
  return (
    <span
      style={{
        padding: "6px 14px",
        borderRadius: "20px",
        background: bg,
        color,
        fontSize: "12px",
        fontWeight: 600,
      }}
    >
      {label}
    </span>
  );
}
