from __future__ import annotations

import json
import re
from typing import Any

from ..llm import chat_completion_json


def generate_preference_insights(
    module_code: str,
    module_name: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    chunk_size: int = 8,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for q in questions:
        number = q.get("number")
        answer = answers.get(str(number))
        if answer in (None, ""):
            continue
        selected.append(
            {
                "number": number,
                "question": q.get("question"),
                "answer": answer,
                "options": q.get("options") or [],
                "option_scores": q.get("option_scores") or [],
                "domain": q.get("domain") or "general",
            }
        )
    if not selected:
        return []

    insights: dict[Any, str] = {}
    for start in range(0, len(selected), chunk_size):
        chunk = selected[start : start + chunk_size]
        prompt = f"""
You write personal, useful answer interpretations for a Traitence preference assessment.
Return JSON only: {{"insights":[{{"number":<number>,"insight":"<paragraph>"}}]}}.

Rules:
- Use the exact question wording and the exact option the user chose to understand the answer, but never quote, repeat, or restate either in the interpretation.
- Write a short paragraph of 3-4 natural sentences, about 60-110 words.
- Explain what this answer may suggest about the user's preferences, priorities, working style, or comfort level in the situation described.
- Interpret the meaning behind the choice without naming the option. Where useful, briefly hint at what a different emphasis would have suggested.
- Do not start with phrases like "You selected", "Your answer was", or "For this question". The reader can already see the question and answer above.
- Sound like a thoughtful human reading the answer, not a template. Avoid repeating the same opener for every item.
- Use suggestive language: "you may", "this points to", "it seems", "you appear inclined to".
- Never call an answer right, wrong, correct, or incorrect. Never mention diagnosis, IQ, personality type, ability, or superiority.
- Do not mention scores or numeric levels.
- Avoid generic filler such as "this suggests a preference" unless it is immediately followed by a concrete, question-specific meaning.
- Return one entry for every provided question number.

Module: {module_code} - {module_name}
Questions and selected answers:
{_format_question_chunk(chunk)}
""".strip()
        try:
            parsed = chat_completion_json(
                [
                    {"role": "system", "content": "You output valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                timeout=120,
                max_tokens=5000,
                reasoning_effort="low",
            )
        except Exception:
            parsed = None
        for item in ((parsed or {}).get("insights") or []):
            if not isinstance(item, dict):
                continue
            num = _number_key(item.get("number"))
            text = item.get("insight")
            if num is not None and isinstance(text, str) and text.strip():
                insights[num] = _normalize_insight(text, item)

    out = []
    for item in selected:
        num = _number_key(item.get("number"))
        text = insights.get(num) if num is not None else ""
        if not text:
            text = _preference_fallback(item)
        out.append(
            {
                "number": num,
                "question": item.get("question"),
                "answer": item.get("answer"),
                "options": item.get("options"),
                "domain": item.get("domain"),
                "insight": text,
            }
        )
    return out


def _format_question_chunk(chunk: list[dict[str, Any]]) -> str:
    lines = []
    for index, item in enumerate(chunk, 1):
        options = item.get("options") or []
        lines.append(
            "\n".join(
                [
                    f"{index}. number: {item.get('number')}",
                    f"   question: {item.get('question')}",
                    f"   chosen option: {item.get('answer')}",
                    f"   all options: {json.dumps(options, ensure_ascii=False)}",
                    f"   domain: {item.get('domain')}",
                ]
            )
        )
    return "\n\n".join(lines)


def _number_key(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return value


def _normalize_insight(text: str, item: dict[str, Any]) -> str:
    paragraph = "\n".join(line.strip() for line in text.strip().splitlines() if line.strip())
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", paragraph) if part.strip()]
    if len(paragraph) < 100 or len(sentences) < 2 or _repeats_item_text(paragraph, item):
        return _preference_fallback(item)
    return paragraph[:2000]


def _repeats_item_text(text: str, item: dict[str, Any]) -> bool:
    lowered = text.lower()
    answer = str(item.get("answer") or "").strip().lower()
    question = str(item.get("question") or "").strip().lower()
    if answer and len(answer) >= 3 and answer in lowered:
        return True
    if question and len(question) >= 24 and question in lowered:
        return True
    return any(phrase in lowered for phrase in ("you selected", "your answer was", "for this question"))


def _preference_fallback(item: dict[str, Any]) -> str:
    domain = str(item.get("domain") or "this area").replace("_", " ")
    position = _option_position(item)
    if position is None:
        leaning = "a distinct leaning"
    elif position >= 0.66:
        leaning = "a stronger leaning"
    elif position <= 0.34:
        leaning = "a more reserved leaning"
    else:
        leaning = "a balanced leaning"
    return (
        f"This response points to {leaning} in the {domain} area, suggesting you may place meaningful weight on this theme when deciding how to act. "
        "It may show up as a tendency rather than a rule, shaped by the situation and the people around you. "
        "Read it alongside your other answers instead of treating it as a fixed label."
    )


def _option_position(item: dict[str, Any]) -> float | None:
    options = item.get("options") or []
    if not isinstance(options, list) or not options:
        return None
    answer = item.get("answer")
    index: int | None = None
    if isinstance(answer, int) and not isinstance(answer, bool) and 0 <= answer < len(options):
        index = answer
    else:
        index = next((i for i, option in enumerate(options) if str(option) == str(answer)), None)
    if index is None:
        return None

    scores = item.get("option_scores") or []
    if isinstance(scores, list) and len(scores) == len(options):
        numeric: list[float] = []
        for value in scores:
            try:
                numeric.append(float(value))
            except (TypeError, ValueError):
                numeric.append(0.0)
        low, high = min(numeric), max(numeric)
        if high > low:
            return (numeric[index] - low) / (high - low)
        return 0.5
    if len(options) == 1:
        return 0.5
    return index / (len(options) - 1)


def generate_question_explanations(per_question: list[dict]) -> dict[str, str]:
    """Return deterministic {question_number(str): explanation} without network calls."""
    results: dict[str, str] = {}
    for q in per_question:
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
        results[num] = _fallback(q)

    return results


def _fallback(q: dict) -> str:
    ca = q.get("correct_answer")
    ua = q.get("user_answer")
    if q.get("correct"):
        return f"Correct. The answer is {ca}."
    if ua in (None, ""):
        return f"The correct answer is {ca}. This question was not answered."
    return f"The correct answer is {ca}. Your selected answer was {ua}, which does not match the required rule/pattern for this item."
