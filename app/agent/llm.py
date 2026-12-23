from __future__ import annotations
import logging
import os
from typing import Any, Optional
import dotenv
from langchain.chat_models import init_chat_model

dotenv.load_dotenv()

logger = logging.getLogger(__name__)


DEFAULT_MODEL = "google_genai:gemini-3.1-flash-lite"


def resolve_model_name(model: Optional[str] = None) -> str:
    """Return the model that will really be used, after replacing unavailable ones."""
    name = model or os.environ.get("AGENT_MODEL") or DEFAULT_MODEL
    if "gemini-3.8-flash" in name or "gemini-2.5-flash" in name:  # overloaded and deprecated
        logger.warning("Model %s is unavailable; using %s", name, DEFAULT_MODEL)
        return DEFAULT_MODEL
    return name


def get_llm(model: Optional[str] = None) -> Any:
    # Ensure Google GenAI finds key from GEMINI_API_KEY or GOOGLE_API_KEY
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if gemini_key:
        os.environ.setdefault("GOOGLE_API_KEY", gemini_key)
        os.environ.setdefault("GEMINI_API_KEY", gemini_key)

    model_name = resolve_model_name(model)

    # Initialize chat model with temperature 0
    return init_chat_model(model_name, temperature=0)
