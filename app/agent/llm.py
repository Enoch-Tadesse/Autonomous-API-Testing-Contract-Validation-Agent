from __future__ import annotations
import logging
import os
from contextvars import ContextVar
from typing import Any, Optional
import dotenv
import httpx
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import AsyncCallbackHandler

dotenv.load_dotenv()

logger = logging.getLogger(__name__)


DEFAULT_MODEL = "google_genai:gemini-3.1-flash-lite"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
MAX_CONSECUTIVE_FAILURES = 3


class VisitorLLM(AsyncCallbackHandler):
    """A visitor's own Gemini key for one run, with a count of the calls made with it.

    It is passed through a context variable, so the key never enters the agent's state, which is
    written to disk after every step.
    """

    def __init__(self, api_key: str):
        self._api_key = api_key
        self.calls = 0
        self.failures = 0
        self.consecutive_failures = 0
        self.problem: Optional[str] = None

    def __repr__(self) -> str:
        return f"VisitorLLM(calls={self.calls}, failures={self.failures})"

    async def on_chat_model_start(self, *args: Any, **kwargs: Any) -> None:
        self.calls += 1

    async def on_llm_end(self, *args: Any, **kwargs: Any) -> None:
        self.consecutive_failures = 0

    async def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self.failures += 1
        self.consecutive_failures += 1
        text = str(error)
        if "429" in text or "RESOURCE_EXHAUSTED" in text:
            self.problem = "Gemini's rate limit or quota for this key was reached."
        elif "503" in text or "UNAVAILABLE" in text:
            self.problem = "Gemini was overloaded."
        else:
            self.problem = "Gemini returned an error."

    def build(self) -> Any:
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            raise RuntimeError("The model failed several times in a row, so this run continues without it")
        return init_chat_model(
            gemini_model_name(), temperature=0, api_key=self._api_key, max_retries=1, timeout=30, callbacks=[self]
        )


visitor_llm: ContextVar[Optional[VisitorLLM]] = ContextVar("visitor_llm", default=None)


class KeyRejected(Exception):
    """The key can't be used. The message is written for the person who entered it."""


def resolve_model_name(model: Optional[str] = None) -> str:
    """Return the model that will really be used, after replacing unavailable ones."""
    name = model or os.environ.get("AGENT_MODEL") or DEFAULT_MODEL
    if "gemini-3.8-flash" in name or "gemini-2.5-flash" in name:  # overloaded and deprecated
        logger.warning("Model %s is unavailable; using %s", name, DEFAULT_MODEL)
        return DEFAULT_MODEL
    return name


def gemini_model_name() -> str:
    """The model for visitors' keys. It must be a Gemini model whatever the server uses for itself."""
    name = resolve_model_name()
    return name if name.startswith("google_genai:") else DEFAULT_MODEL


async def check_gemini_key(api_key: str) -> None:
    """Ask Google about the model with this key. This uses no tokens."""
    model = gemini_model_name().removeprefix("google_genai:")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{GEMINI_API}/models/{model}", headers={"x-goog-api-key": api_key})
    except httpx.HTTPError:
        raise KeyRejected("The key couldn't be checked because Google didn't answer. Try again in a moment.") from None
    if response.status_code == 200:
        return
    if response.status_code == 429:
        raise KeyRejected("This key has used up its Gemini quota. Wait a minute, or use another key.")
    if response.status_code == 404:
        raise KeyRejected(f"This key can't use the model {model}.")
    if response.status_code >= 500:
        raise KeyRejected("Gemini isn't available right now. Try again in a moment.")
    if response.status_code == 403:
        raise KeyRejected("This key isn't allowed to use the Gemini API. Check its restrictions in Google AI Studio.")
    raise KeyRejected("Google rejected this key. Copy it again from Google AI Studio.")


def get_llm(model: Optional[str] = None) -> Any:
    visitor = visitor_llm.get()
    if visitor is not None:
        return visitor.build()

    # Ensure Google GenAI finds key from GEMINI_API_KEY or GOOGLE_API_KEY
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if gemini_key:
        os.environ.setdefault("GOOGLE_API_KEY", gemini_key)
        os.environ.setdefault("GEMINI_API_KEY", gemini_key)

    model_name = resolve_model_name(model)

    # Initialize chat model with temperature 0
    return init_chat_model(model_name, temperature=0)
