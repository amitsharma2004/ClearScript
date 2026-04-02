"""
Translation Service — Gemini adapter (pluggable interface).
Swap the LLM by replacing the implementation of `translate_text`.
"""

import os
import logging
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

genai.configure(api_key=os.getenv("GEMINI_API_KEY", ""))


async def translate_text(text: str, target_language: str, source_language: str = "") -> str:
    """
    Translate `text` into `target_language` using Gemini 1.5 Flash.

    Args:
        text: The original transcript text.
        target_language: Full language name, e.g. "Spanish", "French".
        source_language: Optional hint for the source language.

    Returns:
        Translated string. Returns original text on failure.
    """
    if not text.strip():
        return ""

    try:
        model = genai.GenerativeModel("gemini-3-flash-preview")
        source_hint = f" (originally in {source_language})" if source_language else ""
        prompt = (
            f"Translate the following text{source_hint} into {target_language}. "
            f"Return ONLY the translated text with no additional commentary:\n\n{text}"
        )
        response = await model.generate_content_async(prompt)
        return response.text.strip()

    except Exception as e:
        logger.error(f"Translation error: {e}")
        return text  # Graceful degradation: return original
