/**
 * RecordButton — animated start/stop recording toggle.
 */

import React from "react";

interface Props {
  isRecording: boolean;
  onStart: () => void;
  onStop: () => void;
}

export const RecordButton: React.FC<Props> = ({ isRecording, onStart, onStop }) => {
  return (
    <button
      onClick={isRecording ? onStop : onStart}
      style={{
        display: "flex",
        alignItems: "center",
        gap: "10px",
        padding: "14px 28px",
        borderRadius: "50px",
        border: "none",
        cursor: "pointer",
        fontSize: "15px",
        fontWeight: 600,
        fontFamily: "Inter, sans-serif",
        transition: "all 0.2s ease",
        background: isRecording
          ? "linear-gradient(135deg, #ef4444, #dc2626)"
          : "linear-gradient(135deg, #6366f1, #4f46e5)",
        color: "#fff",
        boxShadow: isRecording
          ? "0 0 0 4px rgba(239,68,68,0.25), 0 4px 16px rgba(239,68,68,0.4)"
          : "0 4px 16px rgba(99,102,241,0.4)",
      }}
    >
      {isRecording ? (
        <>
          <span
            style={{
              width: "10px",
              height: "10px",
              background: "#fff",
              borderRadius: "2px",
              display: "inline-block",
            }}
          />
          Stop Recording
        </>
      ) : (
        <>
          <span
            style={{
              width: "10px",
              height: "10px",
              background: "#fff",
              borderRadius: "50%",
              display: "inline-block",
            }}
          />
          Start Recording
        </>
      )}
    </button>
  );
};
