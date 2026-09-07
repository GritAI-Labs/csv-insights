#!/usr/bin/env python
"""Narrator for CSV -> Insights (#12): turns a COMPUTED profile into plain-English findings.

Hard rule (honest by construction): the model is given only the numbers profiler.py already computed
and is told to use those and invent none. It writes the story; pandas owns the arithmetic. Same
grounded discipline as the #10 RAG app.

Backends (INSIGHTS_LLM_BACKEND):
  - "ollama" (default) — local model on our GPU fleet. Free, private.
  - "claude"           — Anthropic API (ANTHROPIC_API_KEY). Higher quality, paid.
Errors log the exception TYPE only — never repr — so a key can't leak into logs.
"""
import json
import os
import re
import urllib.request

# Units the model sometimes appends to numbers even though they're NOT in the data. Stripped
# deterministically when they directly follow a digit — the honest guarantee, independent of whether
# the model obeyed the prompt. '%' is deliberately NOT here: percentages are computed by profiler.py.
_UNIT_RE = re.compile(
    r"(?<=\d)\s?"
    r"(°\s?[CF]|℃|℉"
    r"|degrees?\s+(?:celsius|fahrenheit|c|f)"
    r"|millimeters?|centimeters?|kilometers?|kilograms?"
    r"|meters?\s+per\s+second|miles?\s+per\s+hour"
    r"|mm|cm|km/h|km|kg|m/s|mph|inches|inch)"
    r"\b",
    re.IGNORECASE)


def _strip_units(text: str) -> str:
    """Remove conventional units the model bolted onto numbers (mm, °C, m/s, ...). Keeps %."""
    return _UNIT_RE.sub("", text)

BACKEND      = os.environ.get("INSIGHTS_LLM_BACKEND", "ollama").lower()
OLLAMA_URL   = os.environ.get("INSIGHTS_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("INSIGHTS_OLLAMA_MODEL", "qwen2.5:7b")
ANTHROPIC_KEY   = (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or None
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5")

SYSTEM = (
    "You are a careful data analyst. You are given a STRUCTURED PROFILE of a dataset — shape, per-column "
    "statistics, correlations, and data-quality flags — all already computed. Write a short, plain-English "
    "briefing for a non-technical reader.\n"
    "RULES:\n"
    "- Use ONLY numbers that appear in the profile. Never invent or estimate a statistic. If you want to "
    "cite a figure, it must be one given to you.\n"
    "- Do NOT assume or state units of measurement (mm, inches, °C, $, m/s, etc.) — units are not in the "
    "profile. Write values as plain numbers referenced by column name. "
    'Example: write "the average temp_max is 16.4" — NOT "the average is 16.4°C".\n'
    "- Do NOT describe HOW a statistic was computed (e.g. don't say 'three standard deviations from the "
    "mean' or invent a formula). State what the numbers show, not the method behind them.\n"
    "- Lead with the 3-5 most interesting, decision-relevant findings.\n"
    "- Call out data-quality issues (missing data, outliers, duplicates) honestly.\n"
    "- End with 2-3 concrete follow-up questions the data could answer next.\n"
    "- Be concise and concrete. Use short paragraphs or bullets. No preamble like 'Here is'."
)


def _facts(prof: dict) -> str:
    """Compact, model-friendly rendering of the computed profile (numbers only)."""
    L = []
    L.append(f"Dataset: {prof['name']} — {prof['shape']['rows']} rows x {prof['shape']['cols']} columns.")
    if prof.get("duplicate_rows"):
        L.append(f"Duplicate rows: {prof['duplicate_rows']}.")
    for dt in prof.get("datetime_cols", []):
        L.append(f"Date column '{dt['name']}' spans {dt['start']} to {dt['end']} ({dt['span_days']} days).")
    for c in prof["columns"]:
        if c["role"] == "numeric":
            s = c["stats"]
            L.append(f"NUMERIC {c['name']}: mean={s.get('mean')}, std={s.get('std')}, "
                     f"min={s.get('min')}, median={s.get('median')}, max={s.get('max')}, "
                     f"skew={s.get('skew')}, outliers={s.get('outliers')} ({s.get('outlier_pct')}%), "
                     f"missing={c['missing_pct']}%.")
        elif c["role"] == "categorical":
            s = c["stats"]
            top = ", ".join(f"{t['value']}={t['pct']}%" for t in s["top"][:5])
            L.append(f"CATEGORICAL {c['name']}: {s['unique']} unique; top: {top}; missing={c['missing_pct']}%.")
    if prof.get("top_correlations"):
        cor = "; ".join(f"{p['a']}~{p['b']}={p['r']}" for p in prof["top_correlations"])
        L.append(f"Correlations (Pearson r): {cor}.")
    if prof.get("flags"):
        L.append("Data-quality flags: " + "; ".join(prof["flags"]) + ".")
    return "\n".join(L)


def _ollama(system, user):
    body = json.dumps({"model": OLLAMA_MODEL,
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": user}],
                       "stream": False, "options": {"temperature": 0.4, "num_predict": 700}}).encode()
    req = urllib.request.Request(OLLAMA_URL + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())["message"]["content"].strip()


def _claude(system, user):
    body = json.dumps({"model": ANTHROPIC_MODEL, "max_tokens": 900, "system": system,
                       "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    data = json.loads(urllib.request.urlopen(req, timeout=120).read())
    return "".join(b.get("text", "") for b in data.get("content", [])).strip()


def narrate(prof: dict) -> str:
    """Return a plain-English findings briefing grounded in the computed profile."""
    facts = _facts(prof)
    user = f"Here is the computed profile of the dataset:\n\n{facts}\n\nWrite the briefing."
    try:
        text = _claude(SYSTEM, user) if BACKEND == "claude" else _ollama(SYSTEM, user)
    except Exception as e:
        print(f"narrate error: backend={BACKEND} {type(e).__name__}")   # TYPE only — never repr/secrets
        return ("_The narrator is unavailable right now, but every statistic above and every chart is "
                "computed directly from your file._")
    return _strip_units(text) if text else "_No narrative was produced._"


if __name__ == "__main__":
    from profiler import profile_csv
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "samples/seattle-weather.csv"
    prof = profile_csv(p)
    print("=== FACTS SENT TO MODEL ===")
    print(_facts(prof))
    print("\n=== NARRATIVE ===")
    print(narrate(prof))
