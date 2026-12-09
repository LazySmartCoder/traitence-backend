from __future__ import annotations

import json
from urllib import request, error

from django.conf import settings


def _ollama_url() -> str:
    return getattr(settings, "OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def _model() -> str:
    return getattr(settings, "OLLAMA_MODEL", "gemma3:1b")


def generate_question_explanations(per_question: list[dict[str, Any]]) -> dict[str, str]:
    """Return {question_number(str): explanation} using local Ollama gemma3:1b.
    Falls back to deterministic explanation on any failure."""
    results: dict[str, str] = {}
    pending: list[dict] = []
    for q in questions:
        num = str(q.get("number"))
        if q.get("domain") == "memory_recall":
            ua = q.get("user_answer")
            ca = q.get("correct_answer")
            if q.get("correct"):
                results[num] = f"Correct. You recalled the sequence exactly as shown ({ca})."
            elif ua:
                results[num] = f"The correct sequence was {ca}. Your answer ({ua}) differed in order or characters, so compare it position by position against the target."
            else:
                results[num] = f"The correct sequence was {ca}. No answer was entered, so this was marked incorrect."
            continue
        pending.append(q)

    # batch in small chunks to keep prompt/context reliable
    chunk_size = 10
    for i in range(0, len(pending), chunk_size):
        chunk = pending[i:i + chunk_size]
        prompt = _build_prompt(chunk)
        text = _call_ollama(prompt)
        parsed = _parse_numbered(text, [str(q.get("number")) for q in chunk])
        for q in chunk:
            num = str(q.get("number"))
            results[num] = parsed.get(num) or _fallback(q)

    return results


def _build_prompt(items: list[dict]) -> str:
    lines = [
        "You are an expert aptitude-test tutor. For each question below, write a short, clear solution explanation (2-4 sentences).",
        "Explain WHY the correct answer is correct and the key reasoning/pattern/rule. Do not mention AI. Do not give IQ/percentile claims.",
        "Return ONLY the explanations in this exact format, one per line: <number>. <explanation>",
        "",
    ]
    for q in items:
        opts = q.get("options") or []
        opt_text = "; ".join(f"{chr(65+i)}) {o}" for i, o in enumerate(opts)) if opts else "(no options)"
        ua = q.get("user_answer")
        lines.append(f"Question {q.get('number')} [{q.get('domain')}, {q.get('difficulty')}]: {q.get('question')}")
        lines.append(f"Options: {opt_text}")
        lines.append(f"Correct answer: {q.get('correct_answer')}")
        lines.append(f"User answer: {ua if ua not in (None, '') else 'No answer'}")
        lines.append("")
    lines.append("Explanations:")
    return "\n".join(lines)


def _call_ollama(prompt: str) -> str:
    payload = json.dumps({
        "model": _model(),
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 900},
    }).encode("utf-8")
    req = request.Request(
        f"{_ollama_url()}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return (body.get("response") or "").strip()
    except Exception:
        return ""


def _parse_numbered(text: str, numbers: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not text:
        return out
    current = None
    buf: list[str] = []
    import re
    for line in text.splitlines():
        m = re.match(r"^\s*(\d+)\s*[\).:\-]\s*(.+)$", line.strip())
        if m and m.group(1) in numbers:
            if current and buf:
                out[current] = " ".join(buf).strip()
            current = m.group(1)
            buf = [m.group(2).strip()]
        elif current and line.strip():
            buf.append(line.strip())
    if current and buf:
        out[current] = " ".join(buf).strip()
    return out


def _fallback(q: dict) -> str:
    ca = q.get("correct_answer")
    ua = q.get("user_answer")
    if q.get("correct"):
        return f"Correct. The answer is {ca}."
    if ua in (None, ""):
        return f"The correct answer is {ca}. This question was not answered."
    return f"The correct answer is {ca}. Your selected answer was {ua}, which does not match the required rule/pattern for this item."
