/**
 * TranscriptPanel — displays the original speech transcript in real-time.
 */

import React, { useEffect, useRef } from "react";

interface Props {
  lines: { text: string; detectedLanguage?: string; timestamp: number }[];
  title: string;
  accent: string;
  partialText?: string; // Live interim text from Vosk
}

export const TranscriptPanel: React.FC<Props> = ({ lines, title, accent, partialText }) => {
  const bottomRef = useRef<HTMLDivElement>(null);

  // Auto-scroll to latest line
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [lines]);

  return (
    <div
      style={{
        flex: 1,
        display: "flex",
        flexDirection: "column",
        background: "#0f172a",
        borderRadius: "16px",
        border: `1px solid ${accent}33`,
        overflow: "hidden",
        minHeight: "400px",
      }}
    >
      {/* Header */}
      <div
        style={{
          padding: "16px 20px",
          borderBottom: `1px solid ${accent}22`,
          display: "flex",
          alignItems: "center",
          gap: "10px",
          background: `${accent}11`,
        }}
      >
        <div
          style={{
            width: "8px",
            height: "8px",
            borderRadius: "50%",
            background: accent,
          }}
        />
        <span
          style={{
            fontSize: "13px",
            fontWeight: 600,
            color: accent,
            textTransform: "uppercase",
            letterSpacing: "0.08em",
          }}
        >
          {title}
        </span>
        <span
          style={{
            marginLeft: "auto",
            fontSize: "11px",
            color: "#64748b",
            background: "#1e293b",
            padding: "2px 8px",
            borderRadius: "10px",
          }}
        >
          {lines.length} segment{lines.length !== 1 ? "s" : ""}
        </span>
      </div>

      {/* Content */}
      <div
        style={{
          flex: 1,
          overflowY: "auto",
          padding: "20px",
          display: "flex",
          flexDirection: "column",
          gap: "12px",
        }}
      >
        {lines.length === 0 && !partialText ? (
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              flex: 1,
              color: "#334155",
              gap: "8px",
            }}
          >
            <span style={{ fontSize: "32px" }}>🎙️</span>
            <span style={{ fontSize: "14px" }}>
              {title.includes("Translation")
                ? "Translation will appear here"
                : "Transcript will appear here"}
            </span>
          </div>
        ) : (
          <>
            {lines.map((line, i) => (
              <div key={i} style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                <p
                  style={{
                    margin: 0,
                    fontSize: "15px",
                    lineHeight: "1.7",
                    color: "#e2e8f0",
                    borderLeft: `3px solid ${accent}66`,
                    paddingLeft: "12px",
                  }}
                >
                  {line.text}
                </p>
              </div>
            ))}
            {/* Live partial/interim text */}
            {partialText && (
              <p
                style={{
                  margin: 0,
                  fontSize: "15px",
                  lineHeight: "1.7",
                  color: "#94a3b8",
                  borderLeft: `3px dashed ${accent}44`,
                  paddingLeft: "12px",
                  fontStyle: "italic",
                }}
              >
                {partialText}…
              </p>
            )}
          </>
        )}
        <div ref={bottomRef} />
      </div>
    </div>
  );
};
