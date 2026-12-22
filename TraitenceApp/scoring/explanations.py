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
    chunk_size: int = 30,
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
Sound like the reader's confident, funky best friend: upbeat, normal, positive, warm, and genuinely on their side, while staying exact and non-judgemental.
Return JSON only: {{"insights":[{{"number":<number>,"insight":"<paragraph>"}}]}}.

Rules:
- Use the exact question wording and the exact option the user chose to understand the answer, but never quote, repeat, or restate either in the interpretation.
- Write a short paragraph of 3-4 natural sentences, about 60-110 words.
- Explain what this answer may suggest about the user's preferences, priorities, working style, or comfort level in the situation described.
- Interpret the meaning behind the choice without naming the option. Where useful, briefly hint at what a different emphasis would have suggested.
- Do not start with phrases like "You selected", "Your answer was", or "For this question". The reader can already see the question and answer above.
- Sound like a thoughtful human reading the answer, not a template. Avoid repeating the same opener for every item.
- Use suggestive language: "you may", "this points to", "it seems", "you appear inclined to".
- Use friendly outcome wording: 'got it right', 'good try', or 'skipped'. Never call an answer right, wrong, correct, or incorrect. Never mention diagnosis, IQ, personality type, ability, or superiority.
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
                max_tokens=min(4000, max(1200, len(chunk) * 120)),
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
        lines.append(
            "\n".join(
                [
                    f"{index}. number: {item.get('number')}",
                    f"   question: {item.get('question')}",
                    f"   chosen option: {item.get('answer')}",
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


def generate_question_explanations(
    per_question: list[dict],
    module_code: str = "IQ",
    module_name: str = "Intelligence & Cognitive Ability",
    chunk_size: int = 30,
) -> dict[str, str]:
    results = _deterministic_question_explanations(per_question)
    if not per_question:
        return results

    selected: list[dict[str, Any]] = []
    for q in per_question:
        selected.append(
            {
                "number": q.get("number"),
                "question": q.get("question"),
                "user_answer": q.get("user_answer"),
                "correct_answer": q.get("correct_answer"),
                "correct": bool(q.get("correct")),
                "answered": bool(q.get("answered")),
                "domain": q.get("domain") or "general",
                "difficulty": q.get("difficulty") or "moderate",
            }
        )

    by_number = {str(item.get("number")): item for item in selected}
    for start in range(0, len(selected), chunk_size):
        chunk = selected[start : start + chunk_size]
        prompt = f"""
You write funky, easy-to-follow solution explanations for Traitence's {module_name} ({module_code}) assessment.
Sound like the reader's confident best friend: upbeat, normal, positive, warm, and genuinely on their side.
Return JSON only: {{"explanations":[{{"number":<number>,"concept":"<1 sentence>","steps":["<step 1>","<step 2>","<step 3>"],"takeaway":"<1-2 sentences>"}}]}}.

Rules:
- Be warm, encouraging, and clear — like a funky best friend who believes in them. Never rude, harsh, or judgmental.
- Use the supplied correctness flag as the source of truth. Do not decide correctness yourself.
- Address the reader as "you". Use plain, simple language.
- concept: in one friendly sentence, name the idea/skill this question is about (not a restatement of the question).
- steps: give 2-4 short ordered actions that lead to the best answer. Start each step with a verb.
- takeaway: one friendly, reusable tip for similar questions. For missed/skipped items, frame it as something to try next time (never a weakness).
- For correct items, celebrate what worked. For missed or skipped items, be gentle and encouraging.
- Do not write a separate answer line; the answer check is added for you.
- Never mention IQ scores, percentiles, rankings, diagnoses, ability, superiority or fixed labels.
- Do not quote the selected answer or the correct answer verbatim; focus on the reasoning.
- Do not start with "You selected", "Your answer was", or "For this question".
- Return one entry for every provided question number.

Questions, recorded outcomes and answers:
{_format_iq_question_chunk(chunk)}
""".strip()
        try:
            parsed = chat_completion_json(
                [
                    {"role": "system", "content": "You output valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                timeout=120,
                max_tokens=min(4000, max(1200, len(chunk) * 140)),
                reasoning_effort="low",
            )
        except Exception:
            continue
        for item in ((parsed or {}).get("explanations") or []):
            if not isinstance(item, dict):
                continue
            key = _number_key(item.get("number"))
            if key is None:
                continue
            num = str(key)
            if num not in by_number:
                continue
            formatted = _format_structured_explanation(item, by_number[num])
            if formatted:
                results[num] = formatted

    return results


def _deterministic_question_explanations(per_question: list[dict]) -> dict[str, str]:
    results: dict[str, str] = {}
    for q in per_question:
        num = str(q.get("number"))
        concept, steps, takeaway = _domain_explanation_parts(q)
        results[num] = "\n".join(
            [
                f"Concept: {concept}",
                "Solution steps: " + " ".join(f"{index}. {step}" for index, step in enumerate(steps, 1)),
                f"Answer check: {_answer_check(q)}",
                f"Takeaway: {takeaway}",
            ]
        )
    return results


def _domain_explanation_parts(q: dict) -> tuple[str, list[str], str]:
    domain = str(q.get("domain") or "general")
    difficulty = str(q.get("difficulty") or "moderate").lower()
    if domain == "memory_recall":
        concept = "This one is about remembering a sequence — keeping the characters and their order in mind."
        steps = [
            "Break the sequence into small chunks and say them in order",
            "Try to rebuild the sequence from memory",
            "Check your version against the original, spot which characters and positions you kept",
        ]
        takeaway = "Chunking the sequence and doing a quick mental replay after a short pause can make recall feel much easier."
    elif domain == "logical_reasoning":
        concept = "This question asks which answer fits all the given clues, without adding extra assumptions."
        steps = [
            "Read each clue and note what it tells you",
            "Test each option against those clues one by one",
            "Keep the option that fits every clue and let go of the ones that don't quite match",
        ]
        takeaway = "Writing the clues down first makes it easier to spot which option truly fits."
    elif domain == "numerical_reasoning":
        concept = "This question is about picking the right calculation for the numbers and units in front of you."
        steps = [
            "Spot the numbers, units, and what the question is asking for",
            "Choose the operation that fits and work it out step by step",
            "Do a quick sense-check (an estimate or reverse calculation) to see if it feels right",
        ]
        takeaway = "A quick estimate first helps you catch small slips before they happen."
    elif domain == "verbal_reasoning":
        concept = "This question is about what the words actually say — not what we might guess beyond them."
        steps = [
            "Read the statement and note exactly what it says",
            "Put the key idea in your own words",
            "Choose the option that matches that idea, and skip ones that add extra assumptions",
        ]
        takeaway = "Sticking closely to the exact wording helps you avoid tempting but unsupported options."
    elif domain == "abstract_reasoning":
        concept = "This question is about spotting the pattern or rule that connects the shapes/items."
        steps = [
            "Look at how things change from one item to the next",
            "Say the rule in one simple sentence",
            "Apply that rule to pick the missing piece and double-check it fits the whole set",
        ]
        takeaway = "Naming the pattern out loud before choosing often makes the answer pop out."
    else:
        concept = "This question checks how you use the information given to reach the answer."
        steps = [
            "Pick out the key information in the question",
            "Apply the rule or relationship it points to",
            "Do a quick check that your result matches what was asked",
        ]
        takeaway = "Working from what's given and double-checking the last step is a great habit."

    difficulty_note = {
        "easy": "The clues you need are right there — take it one piece at a time.",
        "moderate": "It helps to combine a couple of clues before choosing.",
        "hard": "Breaking it into smaller parts and checking each one makes it manageable.",
    }.get(difficulty)
    if difficulty_note:
        steps.append(difficulty_note)
    return concept, steps, takeaway


def _answer_check(q: dict) -> str:
    ca = q.get("correct_answer")
    if q.get("correct"):
        return "Nice work — your answer matched the best answer for this one."
    if q.get("user_answer") in (None, ""):
        return f"The best answer here is {ca}. You skipped this one, so it didn't add points — totally okay."
    return f"The correct answer is {ca}. Yours was a good try — the steps above show a path that works."


def _format_structured_explanation(item: dict[str, Any], q: dict[str, Any]) -> str:
    default_concept, default_steps, default_takeaway = _domain_explanation_parts(q)
    concept = _normalize_iq_explanation(item.get("concept") or item.get("explanation") or item.get("text"))
    raw_steps = item.get("steps") or item.get("solution_steps") or []
    steps = [
        normalized
        for step in raw_steps if isinstance(raw_steps, list)
        for normalized in [_normalize_iq_explanation(step)]
        if normalized
    ][:5]
    takeaway = _normalize_iq_explanation(item.get("takeaway"))

    if concept and not _is_usable_iq_explanation(concept, q):
        return ""
    if len(steps) < 2:
        steps = default_steps
    if not takeaway:
        takeaway = default_takeaway
    if not concept:
        concept = default_concept

    return "\n".join(
        [
            f"Concept: {concept}",
            "Solution steps: " + " ".join(f"{index}. {step}" for index, step in enumerate(steps, 1)),
            f"Answer check: {_answer_check(q)}",
            f"Takeaway: {takeaway}",
        ]
    )


def _format_iq_question_chunk(chunk: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for index, item in enumerate(chunk, 1):
        lines.append(
            "\n".join(
                [
                    f"{index}. number: {item.get('number')}",
                    f"   domain: {item.get('domain')}",
                    f"   difficulty: {item.get('difficulty')}",
                    f"   question: {item.get('question')}",
                    f"   recorded outcome: {'got it right' if item.get('correct') else 'a good try or skipped'}",
                    f"   what you entered: {item.get('user_answer') if item.get('answered') else 'skipped this one'}",
                    f"   best answer: {item.get('correct_answer')}",
                ]
            )
        )
    return "\n\n".join(lines)


def _normalize_iq_explanation(text: Any) -> str:
    paragraph = "\n".join(line.strip() for line in str(text or "").strip().splitlines() if line.strip())
    return paragraph[:2000]


def _is_usable_iq_explanation(text: Any, item: dict[str, Any]) -> bool:
    paragraph = _normalize_iq_explanation(text)
    if len(paragraph) < 15:
        return False
    lowered = paragraph.lower()
    if any(phrase in lowered for phrase in ("you selected", "your answer was", "for this question")):
        return False
    for value in (item.get("user_answer"), item.get("correct_answer")):
        raw = str(value or "").strip().lower()
        if len(raw) >= 3 and raw in lowered:
            return False
    return True

