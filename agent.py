"""Agent layer: explains an ALREADY COMPUTED recovery decision.

The score and verdict come from scoring.py / nutrition.py and are never changed here.
Set ANTHROPIC_API_KEY to use Claude; without it the agent falls back to an offline template,
which keeps the demo and tests working and gives you a 'no-LLM' baseline for the paper.
"""
import os
import re

import requests

from nutrition import calorie_status, final_advice
from rag import Retriever

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
_retriever = None

SYSTEM = (
    "You explain a training-readiness decision that has ALREADY been computed by code. "
    "Never change or contradict the verdict. Use only the numbered source notes for general claims "
    "and cite them like [1]. Do not diagnose or give medical advice. Be warm and concrete, at most "
    "110 words, plain text with no markdown. If a note does not help, do not cite it."
)


def get_retriever():
    global _retriever
    if _retriever is None:
        _retriever = Retriever()
    return _retriever


def build_query(result, today, cal_label, goal):
    """Turn the user's current state into a retrieval query."""
    comps = result.get("components", {})
    q = ["recovery"]
    if comps.get("hrv", {}).get("z", 0) <= -1:
        q.append("low hrv below baseline recovery")
    if comps.get("rhr", {}).get("z", 0) >= 1:
        q.append("elevated resting heart rate fatigue")
    if (today.get("sleep_hours") or 8) < 6.5:
        q.append("short sleep inadequate sleep training")
    if comps.get("load", {}).get("ratio", 0) >= 1.3:
        q.append("intensified training overreaching")
    if cal_label in ("far_below", "slightly_below"):
        q.append("low energy availability under-eating carbohydrate fatigue")
    if goal == "cut":
        q.append("protein deficit training")
    if result.get("verdict") == "train" or len(q) == 1:
        q.append("hrv baseline guided training adjust")   # default topic when nothing else stands out
    return " ".join(q)


def _prompt(result, today, goal, target, eaten, cal_msg, headline, passages):
    notes = "\n".join(f"[{i}] ({p['cite']}) {p['text']}" for i, p in enumerate(passages, 1)) or "(none)"
    comps = ", ".join(f"{k} {v['score']}" for k, v in result["components"].items())
    return (
        f"Verdict (fixed): {headline}. Recovery score {result['score']}/100. Component scores: {comps}.\n"
        f"Today's data: sleep {today.get('sleep_hours')} h, HRV {today.get('hrv_ms')} ms, "
        f"resting HR {today.get('resting_hr')} bpm, training load {today.get('workout_load')}.\n"
        f"Goal: {goal}, calorie target {target} kcal, eaten so far {eaten} kcal. Calorie check: {cal_msg}\n\n"
        f"Source notes:\n{notes}\n\nWrite the explanation for the user."
    )


def _call_claude(prompt):
    r = requests.post(
        API_URL, timeout=60,
        headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                 "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": 400, "system": SYSTEM,
              "messages": [{"role": "user", "content": prompt}]},
    )
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json().get("content", [])).strip()


def _offline(headline, detail, cal_msg, eaten, passages):
    text = f"{headline}. {detail}"
    if eaten:
        text += f" {cal_msg}"
    if passages:
        first = passages[0]["text"].split(". ")[0].rstrip(".")
        text += f" Why: {first} [1]."
    return text


def explain(result, today, goal, target, eaten, use_rag=True, use_llm=None):
    """Return {'text', 'sources', 'mode', 'query'}. `use_rag` / `use_llm` let you run ablations."""
    use_llm = bool(os.getenv("ANTHROPIC_API_KEY")) if use_llm is None else use_llm
    cal_label, cal_msg = calorie_status(goal, target, eaten) if eaten else ("unknown", "No calories logged yet.")
    headline, detail = final_advice(result["verdict"], cal_label)

    query = build_query(result, today, cal_label, goal)
    passages = get_retriever().search(query, k=3) if use_rag else []

    mode = "claude" if use_llm else "offline"
    if use_llm:
        try:
            text = _call_claude(_prompt(result, today, goal, target, eaten, cal_msg, headline, passages))
        except Exception as e:   # noqa: BLE001
            mode, text = f"offline (Claude call failed: {type(e).__name__})", _offline(
                headline, detail, cal_msg, eaten, passages)
    else:
        text = _offline(headline, detail, cal_msg, eaten, passages)

    # References are attached by code from what was actually cited, never written by the model
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(passages)})
    sources = [passages[n - 1] for n in cited]
    return {"text": text, "sources": sources, "mode": mode, "query": query,
            "headline": headline, "retrieved": passages}
