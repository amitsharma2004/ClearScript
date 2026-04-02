/**
 * LanguageSelector — dropdown for choosing the target translation language.
 */

import React from "react";

const LANGUAGES = [
  { code: "Spanish", label: "🇪🇸 Spanish" },
  { code: "French", label: "🇫🇷 French" },
  { code: "German", label: "🇩🇪 German" },
  { code: "Italian", label: "🇮🇹 Italian" },
  { code: "Portuguese", label: "🇵🇹 Portuguese" },
  { code: "Chinese (Simplified)", label: "🇨🇳 Chinese (Simplified)" },
  { code: "Japanese", label: "🇯🇵 Japanese" },
  { code: "Korean", label: "🇰🇷 Korean" },
  { code: "Arabic", label: "🇸🇦 Arabic" },
  { code: "Hindi", label: "🇮🇳 Hindi" },
  { code: "Russian", label: "🇷🇺 Russian" },
  { code: "Dutch", label: "🇳🇱 Dutch" },
  { code: "Swedish", label: "🇸🇪 Swedish" },
  { code: "Polish", label: "🇵🇱 Polish" },
  { code: "Turkish", label: "🇹🇷 Turkish" },
  { code: "English", label: "🇬🇧 English" },
];

interface Props {
  value: string;
  onChange: (lang: string) => void;
  disabled?: boolean;
}

export const LanguageSelector: React.FC<Props> = ({ value, onChange, disabled }) => (
  <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
    <label
      style={{
        fontSize: "12px",
        fontWeight: 600,
        color: "#94a3b8",
        textTransform: "uppercase",
        letterSpacing: "0.08em",
      }}
    >
      Translate To
    </label>
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      style={{
        background: "#1e293b",
        color: "#e2e8f0",
        border: "1px solid #334155",
        borderRadius: "8px",
        padding: "10px 14px",
        fontSize: "14px",
        fontFamily: "Inter, sans-serif",
        cursor: disabled ? "not-allowed" : "pointer",
        outline: "none",
        minWidth: "200px",
        opacity: disabled ? 0.6 : 1,
      }}
    >
      {LANGUAGES.map((lang) => (
        <option key={lang.code} value={lang.code}>
          {lang.label}
        </option>
      ))}
    </select>
  </div>
);
