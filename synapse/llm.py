"""Thin wrapper around the Anthropic SDK.

Synapse works without Claude (demo mode: seeded course, quizzes, every graph
query). Claude adds reading your own notes and the conversational tutor.
"""

from __future__ import annotations

import os
from functools import lru_cache

MODEL = os.environ.get("SYNAPSE_MODEL", "claude-opus-5-5")
# Server-side fallback: if the model declines a request, the API retries it on
# a fallback model inside the same call instead of just stopping.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@lru_cache(maxsize=1)
def client():
    import anthropic

    return anthropic.Anthropic()


def available() -> bool:
    """True when credentials for the Claude API are configured."""
    if os.environ.get("SYNAPSE_OFFLINE"):
        return False
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    try:  # an `ant auth login` profile also works with the zero-argument client
        client()
        return bool(client().api_key or client().auth_token)
    except Exception:
        return False


def create(**kwargs):
    """messages.create with the model, refusal fallback and defaults filled in."""
    kwargs.setdefault("model", MODEL)
    kwargs.setdefault("max_tokens", 16000)
    return client().beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)


def text_of(response) -> str:
    return "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
