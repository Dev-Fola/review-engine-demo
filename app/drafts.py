"""Draft a grounded review response: retrieve past approved replies, build the prompt, optionally call a model.

With GEMINI_API_KEY set, drafts come from Gemini's free tier. Without it, the app
runs in demo mode: it shows exactly what would be sent to the model (the
retrieved examples and the full prompt) and says plainly that no model is
connected. It never fakes an AI draft.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests

from prompt import system_prompt, user_message
from retrieval import TfidfIndex, load_archive_log

DATA = Path(__file__).resolve().parent.parent / "data"
_CFG = json.loads((DATA / "client.json").read_text(encoding="utf-8"))
_INDEX = TfidfIndex(load_archive_log(DATA / "archive_log.csv"))
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def model_enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def draft(review: str, stars: int, service: str, use_model: bool = True) -> dict:
    examples = _INDEX.query(review, stars, k=3, service=service)
    system = system_prompt(_CFG["client"], _CFG["persona"], service, examples)
    user = user_message(stars, review)
    retrieved = [{"job_id": e.job_id, "stars": e.star_rating, "score": e.score} for e in examples]
    if not (use_model and model_enabled()):
        return {"mode": "demo", "retrieved": retrieved, "prompt": f"{system}\n\n{user}",
                "text": "Demo mode: no AI model is connected, so no draft was generated. Below is the exact "
                        "grounded prompt the model would receive."}
    model = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
    try:
        r = requests.post(GEMINI_URL.format(model=model), timeout=60,
                          headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                          json={"systemInstruction": {"parts": [{"text": system}]},
                                "contents": [{"role": "user", "parts": [{"text": user}]}],
                                "generationConfig": {"temperature": 0}})
        r.raise_for_status()
        text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]).strip()
        return {"mode": f"model:{model}", "retrieved": retrieved, "prompt": f"{system}\n\n{user}", "text": text}
    except (requests.RequestException, KeyError, IndexError) as e:
        return {"mode": "error", "retrieved": retrieved, "prompt": f"{system}\n\n{user}",
                "text": f"The model call failed ({type(e).__name__}). Nothing was drafted; try again later."}
