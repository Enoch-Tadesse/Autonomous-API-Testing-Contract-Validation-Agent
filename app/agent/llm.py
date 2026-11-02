from __future__ import annotations
import os
from typing import Any, Optional
import dotenv
from langchain.chat_models import init_chat_model

dotenv.load_dotenv()


def get_llm(model: Optional[str] = None) -> Any:
    # Ensure Google GenAI finds key from GEMINI_API_KEY or GOOGLE_API_KEY
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if gemini_key:
        os.environ.setdefault("GOOGLE_API_KEY", gemini_key)
        os.environ.setdefault("GEMINI_API_KEY", gemini_key)

    model_name = model or os.environ.get("AGENT_MODEL", "google_genai:gemini-3.1-flash-lite")
    # If 3.8-flash (overloaded) or 2.5-flash (deprecated) is requested, use fast gemini-3.1-flash-lite
    if "gemini-3.8-flash" in model_name or "gemini-2.5-flash" in model_name:
        model_name = "google_genai:gemini-3.1-flash-lite"
    
    # Initialize chat model with temperature 0
    return init_chat_model(model_name, temperature=0)
