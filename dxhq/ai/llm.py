"""Ollama client for operator briefings and 'explain more' tooltips. Fully optional."""
from __future__ import annotations

import httpx

from .. import radio_templates as rt
from ..config import config


def system_prompt() -> str:
    """Built from the operator's own setup (SYSTEM → RADIO & CONTROLS / ANTENNA)."""
    radio = config.radio
    setup = rt.describe(radio, config.data.get("antenna"))
    knobs = [rt.label(radio, k) for k, c in radio.get("controls", {}).items() if c.get("has") and c.get("coach")]
    ctl = f" The controls they can use are: {', '.join(knobs)}." if knobs else ""
    return ("You are DX-HQ's onboard radio-propagation and receiver expert, speaking to a hobbyist shortwave/"
            f"mediumwave listener using a {setup}.{ctl} Only suggest controls from that list. "
            "Explain in plain language first, then add the technical term in parentheses. Be concise, practical, "
            "and specific to the data provided. Never invent station facts not in the data.")


SYSTEM = system_prompt()   # snapshot at import; ask() always uses the live setup


def _pick_model(host: str) -> str:
    """Configured model if installed, otherwise the first installed model."""
    want = config.get("ai", "ollama_model")
    try:
        names = [m["name"] for m in httpx.get(host + "/api/tags", timeout=5).json().get("models", [])]
    except Exception:  # noqa: BLE001
        return want
    if not names or want in names:
        return want
    return next((n for n in names if n.split(":")[0] == want.split(":")[0]), names[0])


def ask(prompt: str, context: dict | None = None, max_tokens: int = 400) -> str:
    host = config.get("ai", "ollama_host").rstrip("/")
    model = _pick_model(host)
    msg = prompt if not context else f"{prompt}\n\nLIVE DATA:\n{context}"
    r = httpx.post(host + "/api/chat", timeout=180, json={
        "model": model, "stream": False, "options": {"num_predict": max_tokens, "temperature": 0.4},
        "messages": [{"role": "system", "content": system_prompt()}, {"role": "user", "content": msg}]})
    r.raise_for_status()
    return r.json()["message"]["content"].strip()


def briefing(ctx: dict) -> str:
    return ask("Write a short 'operator's briefing' (max 8 bullet lines) for tonight's listening session: "
               "what bands and directions look best now and in the next hours, any space-weather concerns, "
               "and 2-3 specific target stations from the list to try, with why.", ctx, 500)


def explain(topic: str, ctx: dict | None = None) -> str:
    return ask(f"Explain '{topic}' for this listener in under 150 words: what it is, why it matters for "
               "their reception right now, and what they can do about it.", ctx, 300)


def interpret_signal(ctx: dict) -> str:
    return ask("Given these live audio metrics and radio settings, explain in 3-4 sentences what is limiting "
               "reception right now and the single best thing to try next on the radio.", ctx, 250)
