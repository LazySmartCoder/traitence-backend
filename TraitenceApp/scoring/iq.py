from __future__ import annotations

import re
from typing import Any

# Traitence IQ scoring engine (deterministic, backend-only).
# - No AI estimates, no population percentiles, no standardized IQ values.
# - Secondary indicators are descriptive performance metrics only (not clinically validated).

DOMAIN_LABELS = {
    "numerical_reasoning": "Numerical reasoning",
    "logical_reasoning": "Logical reasoning",
    "verbal_reasoning": "Verbal reasoning",
    "abstract_reasoning": "Abstract / pattern reasoning",
}

MEMORY_QUESTION_NUMBERS = {23: "seq_1", 39: "seq_2", 49: "seq_3"}  # delayed recall items
MEMORY_STIMULI = {
    "seq_1": {"question": 1, "text": "583714"},
    "seq_2": {"question": 26, "text": "RKTMFH"},
    "seq_3": {"question": 44, "text": "8V3K7R"},
}


def _norm(s: Any) -> str:
    return str(s or "").strip().lower()


def _is_correct(answer: Any, correct: Any) -> bool:
    if correct is None:
        return False
    return _norm(answer) == _norm(correct)


def _clamp100(x: float) -> float:
    return max(0.0, min(100.0, x))


def _safe_mean(values: list[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def _lcs_len(a: str, b: str) -> int:
    # classic DP LCS length for sequence-preservation / character-retention metric
    m, n = len(a), len(b)
    dp = [0] * (n + 1)
    for i in range(1, m + 1):
        prev = 0
        for j in range(1, n + 1):
            tmp = dp[j]
            if a[i - 1] == b[j - 1]:
                dp[j] = prev + 1
            else:
                dp[j] = max(dp[j], dp[j - 1])
            prev = tmp
    return dp[n]


def _alnum(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(s or "")).upper()


def score_memory(stimulus: str, response: Any) -> dict[str, Any]:
    target = _alnum(stimulus)
    given = _alnum(response)
    n = len(target)
    if n == 0:
        return {"character_retention": 0.0, "positional_accuracy": 0.0, "exact_match": False, "entered": bool(given)}
    lcs = _lcs_len(target, given)
    # character retention: how many target chars preserved in order (handles omissions/insertions)
    char_retention = 100.0 * lcs / n
    # positional accuracy: correct char at the same position
    pos_correct = sum(1 for i in range(min(n, len(given))) if given[i] == target[i])
    pos_accuracy = 100.0 * pos_correct / n
    return {
        "character_retention": round(char_retention, 2),
        "positional_accuracy": round(pos_accuracy, 2),
        "exact_match": given == target,
        "entered": bool(given),
        "target_length": n,
        "response_length": len(given),
    }


def compute_iq_scores(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    response_times: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute deterministic IQ assessment metrics.

    answers keys may be question number (as str/int) or question id; we resolve by question number.
    response_times (optional) keyed the same way, values in seconds.
    """
    response_times = response_times or {}
    # index answers/times by question number string
    ans_by_num: dict[str, Any] = {}
    for k, v in (answers or {}).items():
        ans_by_num[str(k)] = v
    time_by_num: dict[str, float] = {}
    for k, v in (response_times or {}).items():
        try:
            time_by_num[str(k)] = float(v)
        except (TypeError, ValueError):
            continue

    total_questions = len(questions)
    answered_count = 0
    correct_count = 0
    total_weight = 0.0
    earned_weight = 0.0

    domain_stats: dict[str, dict[str, float]] = {}
    difficulty_stats: dict[str, dict[str, int]] = {"easy": {"total": 0, "correct": 0, "answered": 0},
                                                   "moderate": {"total": 0, "correct": 0, "answered": 0},
                                                   "hard": {"total": 0, "correct": 0, "answered": 0}}
    per_question: list[dict[str, Any]] = []
    response_time_values: list[float] = []
    correct_time_values: list[float] = []

    # first pass: cognitive (non-memory) + collect memory items separately
    memory_items: list[dict[str, Any]] = []

    for q in questions:
        num = str(q.get("number"))
        domain = q.get("domain") or "unknown"
        difficulty = (q.get("difficulty") or "moderate").lower()
        weight = float(q.get("weightage") or 1)
        correct_answer = q.get("answer")
        user_answer = ans_by_num.get(num)
        answered = user_answer is not None and str(user_answer).strip() != ""
        if answered:
            answered_count += 1

        rt = time_by_num.get(num)
        if rt is not None and rt >= 0:
            response_time_values.append(rt)

        is_mem = domain == "memory_recall" or int(num) in MEMORY_QUESTION_NUMBERS.values() if False else domain == "memory_recall"
        if domain == "memory_recall":
            # memory recall is scored by retention/positional metrics, not MCQ correctness weight
            mem_key = MEMORY_QUESTION_NUMBERS.get(int(q.get("number") or 0))
            stim = MEMORY_STIMULI.get(mem_key, {}).get("text", "")
            mem_score = score_memory(stim, user_answer)
            mem_score.update({"question": int(q.get("number") or 0), "key": mem_key, "difficulty": difficulty})
            memory_items.append(mem_score)
            per_question.append({
                "number": int(q.get("number") or 0),
                "question": q.get("question"),
                "options": q.get("options") or [],
                "correct_answer": correct_answer,
                "user_answer": user_answer if answered else None,
                "domain": domain,
                "difficulty": difficulty,
                "answered": answered,
                "correct": bool(mem_score["exact_match"]),
                "weightage": weight,
                "response_time_seconds": rt,
                "memory": mem_score,
            })
            # memory counts toward accuracy totals as its own items (exact match)
            if answered and mem_score["exact_match"]:
                correct_count += 1
            # do not add memory into weighted cognitive domain totals; handled in memory section
            continue

        # cognitive item
        total_weight += weight
        if difficulty not in difficulty_stats:
            difficulty_stats[difficulty] = {"total": 0, "correct": 0, "answered": 0}
        difficulty_stats[difficulty]["total"] += 1
        if answered:
            difficulty_stats[difficulty]["answered"] += 1

        correct = bool(answered and _is_correct(user_answer, correct_answer))
        earned = weight if correct else 0.0
        if correct:
            correct_count += 1
            if rt is not None and rt >= 0:
                correct_time_values.append(rt)
        earned_weight += earned

        ds = domain_stats.setdefault(domain, {"earned": 0.0, "total": 0.0, "correct": 0, "count": 0, "answered": 0})
        ds["earned"] += earned
        ds["total"] += weight
        ds["count"] += 1
        if answered:
            ds["answered"] += 1
        if correct:
            ds["correct"] += 1
        if correct:
            difficulty_stats[difficulty]["correct"] += 1

        per_question.append({
            "number": int(q.get("number") or 0),
            "question": q.get("question"),
            "options": q.get("options") or [],
            "correct_answer": correct_answer,
            "user_answer": user_answer if answered else None,
            "domain": domain,
            "difficulty": difficulty,
            "answered": answered,
            "correct": correct,
            "weightage": weight,
            "response_time_seconds": rt,
        })

    # overall weighted cognitive score (cognitive items only; memory reported separately but also shown)
    overall_weighted = (100.0 * earned_weight / total_weight) if total_weight > 0 else 0.0

    # domain scores normalized to 100
    domain_scores: dict[str, Any] = {}
    for domain, label in DOMAIN_LABELS.items():
        ds = domain_stats.get(domain, {"earned": 0.0, "total": 0.0, "correct": 0, "count": 0, "answered": 0})
        pct = (100.0 * ds["earned"] / ds["total"]) if ds["total"] > 0 else 0.0
        domain_scores[domain] = {
            "label": label,
            "score": round(_clamp100(pct), 2),
            "earned_weight": round(ds["earned"], 3),
            "total_weight": round(ds["total"], 3),
            "correct": int(ds["correct"]),
            "total_questions": int(ds["count"]),
            "answered": int(ds["answered"]),
            "accuracy_percent": round(_clamp100(100.0 * ds["correct"] / ds["count"]), 2) if ds["count"] else 0.0,
        }

    # difficulty-wise accuracy
    difficulty_accuracy = {}
    for level in ("easy", "moderate", "hard"):
        st = difficulty_stats.get(level, {"total": 0, "correct": 0, "answered": 0})
        total = st["total"]
        difficulty_accuracy[level] = {
            "correct": st["correct"],
            "total": total,
            "answered": st.get("answered", 0),
            "accuracy_percent": round(100.0 * st["correct"] / total, 2) if total else 0.0,
        }

    # response accuracy
    cognitive_total = sum(int(domain_stats.get(d, {}).get("count", 0)) for d in DOMAIN_LABELS)
    cognitive_correct = sum(int(domain_stats.get(d, {}).get("correct", 0)) for d in DOMAIN_LABELS)
    overall_accuracy = (100.0 * correct_count / total_questions) if total_questions else 0.0
    cognitive_accuracy = (100.0 * cognitive_correct / cognitive_total) if cognitive_total else 0.0

    # response time & cognitive efficiency (descriptive)
    avg_response_time = _safe_mean(response_time_values)
    avg_correct_time = _safe_mean(correct_time_values)
    # cognitive efficiency: accuracy per unit time (correct answers per minute), descriptive only
    total_time = sum(response_time_values) if response_time_values else None
    correct_per_minute = (cognitive_correct / (total_time / 60.0)) if total_time and total_time > 0 else None
    # normalized efficiency index (0-100 descriptive): blend of accuracy and pace vs expected
    # expected total time from question estimated_seconds
    expected_total = sum(float(q.get("estimated_seconds") or 30) for q in questions if (q.get("domain") != "memory_recall"))
    pace_ratio = (expected_total / total_time) if total_time and total_time > 0 else None
    # efficiency index: accuracy * gentle pace factor, clamped; descriptive, not a normed IQ metric
    efficiency_index = None
    if pace_ratio is not None:
        pace_factor = max(0.5, min(1.2, pace_ratio))  # cap so rushing doesn't inflate
        efficiency_index = round(_clamp100(cognitive_accuracy * pace_factor), 2)

    # problem-solving performance: weighted score on moderate+hard cognitive items
    ps_earned = ps_total = 0.0
    for q in questions:
        if (q.get("domain") == "memory_recall"):
            continue
        if (q.get("difficulty") or "").lower() not in ("moderate", "hard"):
            continue
        w = float(q.get("weightage") or 1)
        ps_total += w
        num = str(q.get("number"))
        ans = ans_by_num.get(num)
        if ans is not None and str(ans).strip() != "" and _is_correct(ans, q.get("answer")):
            ps_earned += w
    problem_solving = round(_clamp100(100.0 * ps_earned / ps_total), 2) if ps_total else 0.0

    # cognitive consistency: stability of accuracy across domains (lower std dev => higher consistency)
    domain_accs = [domain_scores[d]["accuracy_percent"] for d in DOMAIN_LABELS if d in domain_scores]
    consistency_score = None
    consistency_label = None
    if len(domain_accs) >= 2:
        mean_acc = sum(domain_accs) / len(domain_accs)
        variance = sum((x - mean_acc) ** 2 for x in domain_accs) / len(domain_accs)
        std = variance ** 0.5
        # map std (0..50-ish) to 0..100 consistency (100 = perfectly even)
        consistency_score = round(_clamp100(100.0 - (std * 2)), 2)
        if consistency_score >= 75:
            consistency_label = "Even profile across domains"
        elif consistency_score >= 50:
            consistency_label = "Moderately varied profile across domains"
        else:
            consistency_label = "Uneven profile across domains"

    # memory metrics
    memory_exercises = []
    for m in memory_items:
        memory_exercises.append({
            "exercise": m["key"],
            "question": m["question"],
            "character_retention_percent": m["character_retention"],
            "positional_accuracy_percent": m["positional_accuracy"],
            "exact_match": m["exact_match"],
            "entered": m["entered"],
            "target_length": m["target_length"],
            "response_length": m["response_length"],
        })
    # aggregate memory
    if memory_exercises:
        avg_char_retention = round(sum(m["character_retention_percent"] for m in memory_exercises) / len(memory_exercises), 2)
        avg_pos_accuracy = round(sum(m["positional_accuracy_percent"] for m in memory_exercises) / len(memory_exercises), 2)
        # sequential memory score: emphasize positional accuracy (order) with some credit for retention
        sequential_memory = round(_clamp100(0.6 * avg_pos_accuracy + 0.4 * avg_char_retention), 2)
        memory_retention = round(avg_char_retention, 2)
    else:
        avg_char_retention = avg_pos_accuracy = sequential_memory = memory_retention = None

    # strengths / improvements (by normalized domain score, among domains with items)
    ranked = sorted(
        [(d, domain_scores[d]["score"]) for d in DOMAIN_LABELS if domain_scores.get(d, {}).get("total_questions", 0) > 0],
        key=lambda x: x[1],
        reverse=True,
    )
    strengths = [{"domain": d, "label": DOMAIN_LABELS[d], "score": s} for d, s in ranked[:2]]
    improvements = [{"domain": d, "label": DOMAIN_LABELS[d], "score": s} for d, s in sorted(ranked, key=lambda x: x[1])[:2]]

    return {
        "engine": "traitence-iq-v1",
        "disclaimer": (
            "Descriptive performance metrics based on this assessment's item bank and weightages. "
            "Not a standardized IQ score and not a population percentile."
        ),
        "overall": {
            "weighted_cognitive_score": round(_clamp100(overall_weighted), 2),
            "scale": "0-100",
            "total_questions": total_questions,
            "cognitive_questions": cognitive_total,
            "answered": answered_count,
            "unanswered": total_questions - answered_count,
            "correct": correct_count,
            "cognitive_correct": cognitive_correct,
        },
        "domains": domain_scores,
        "memory": {
            "memory_retention_percent": memory_retention,
            "sequential_memory_score": sequential_memory,
            "average_character_retention_percent": avg_char_retention,
            "average_positional_accuracy_percent": avg_pos_accuracy,
            "exercises": memory_exercises,
            "note": "Descriptive recall metrics (not a clinically validated memory index).",
        },
        "accuracy": {
            "overall_accuracy_percent": round(_clamp100(overall_accuracy), 2),
            "cognitive_accuracy_percent": round(_clamp100(cognitive_accuracy), 2),
            "difficulty_wise_accuracy": difficulty_accuracy,
        },
        "timing": {
            "average_response_time_seconds": round(avg_response_time, 2) if avg_response_time is not None else None,
            "average_correct_response_time_seconds": round(avg_correct_time, 2) if avg_correct_time is not None else None,
            "total_response_time_seconds": round(total_time, 2) if total_time is not None else None,
            "questions_with_timing": len(response_time_values),
            "note": "Descriptive timing metrics (not a clinically validated processing-speed measure).",
        },
        "cognitive_efficiency": {
            "efficiency_index": efficiency_index,
            "correct_per_minute": round(correct_per_minute, 3) if correct_per_minute is not None else None,
            "note": "Descriptive indicator combining accuracy and pace; not a clinically validated metric.",
        },
        "problem_solving": {
            "score": problem_solving,
            "basis": "Weighted accuracy on moderate and hard cognitive items (0-100).",
        },
        "consistency": {
            "score": consistency_score,
            "label": consistency_label,
            "note": "Descriptive stability of accuracy across cognitive domains (not a clinically validated metric).",
        },
        "strengths": strengths,
        "areas_for_improvement": improvements,
        "per_question": per_question,
    }
