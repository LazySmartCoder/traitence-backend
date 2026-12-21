from __future__ import annotations

import re
from typing import Any

DOMAIN_LABELS = {
    "numerical_reasoning": "Numerical reasoning",
    "logical_reasoning": "Logical reasoning",
    "verbal_reasoning": "Verbal reasoning",
    "abstract_reasoning": "Abstract / pattern reasoning",
    "memory_recall": "Memory recall",
}

MEMORY_STIMULI = {
    23: "583714",
    39: "RKTMFH",
    49: "8V3K7R",
}

MEMORY_SCORE_FORMULA = "0.6 × positional accuracy + 0.4 × character retention"
EFFICIENCY_FORMULA = "timed cognitive accuracy × pace factor (expected seconds ÷ actual seconds, capped at 0.5-1.2)"
TRAITENCE_IQ_NAME = "IQ by Traitence"
TRAITENCE_IQ_SCALE_MIN = 70.0
TRAITENCE_IQ_SCALE_MAX = 145.0
TRAITENCE_IQ_FORMULA = "70 + 0.75 × weighted cognitive score"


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


def _recall_source_question(question: dict[str, Any]) -> int | None:
    explicit = question.get("stimulus_question")
    if isinstance(explicit, int):
        return explicit
    if isinstance(explicit, str) and explicit.strip().isdigit():
        return int(explicit.strip())
    match = re.search(r"before\s+question\s+(\d+)", str(question.get("question") or ""), re.IGNORECASE)
    return int(match.group(1)) if match else None


def score_memory(stimulus: str, response: Any) -> dict[str, Any]:
    target = _alnum(stimulus)
    given = _alnum(response)
    n = len(target)
    if n == 0:
        return {
            "character_retention": 0.0,
            "positional_accuracy": 0.0,
            "exact_match": False,
            "entered": bool(given),
            "target_length": 0,
            "response_length": len(given),
            "target": target,
            "response": given,
            "ordered_characters_retained": 0,
            "correct_positions": 0,
            "omissions": 0,
            "insertions": len(given),
        }
    lcs = _lcs_len(target, given)
    char_retention = 100.0 * lcs / n
    pos_correct = sum(1 for i in range(min(n, len(given))) if given[i] == target[i])
    pos_accuracy = 100.0 * pos_correct / n
    return {
        "character_retention": round(char_retention, 2),
        "positional_accuracy": round(pos_accuracy, 2),
        "exact_match": given == target,
        "entered": bool(given),
        "target_length": n,
        "response_length": len(given),
        "target": target,
        "response": given,
        "ordered_characters_retained": lcs,
        "correct_positions": pos_correct,
        "omissions": n - lcs,
        "insertions": max(0, len(given) - lcs),
    }


def compute_iq_scores(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    response_times: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute deterministic assessment metrics from the supplied item bank."""
    response_times = response_times or {}
    ans_by_num: dict[str, Any] = {str(k): v for k, v in (answers or {}).items()}
    time_by_num: dict[str, float] = {}
    for k, v in (response_times or {}).items():
        try:
            time_by_num[str(k)] = float(v)
        except (TypeError, ValueError):
            continue

    stimulus_by_number: dict[int, str] = {}
    for q in questions:
        memorize = q.get("memorize_before")
        number = q.get("number")
        text = memorize.get("text") if isinstance(memorize, dict) else None
        if isinstance(number, int) and isinstance(text, (str, int, float)) and str(text).strip():
            stimulus_by_number[number] = str(text).strip()

    total_questions = len(questions)
    answered_count = 0
    correct_count = 0
    total_weight = 0.0
    earned_weight = 0.0

    domain_stats: dict[str, dict[str, float]] = {}
    difficulty_stats: dict[str, dict[str, int]] = {
        level: {"total": 0, "correct": 0, "answered": 0, "unanswered": 0}
        for level in ("easy", "moderate", "hard")
    }
    per_question: list[dict[str, Any]] = []
    all_time_values: list[float] = []
    cognitive_time_values: list[float] = []
    cognitive_correct_time_values: list[float] = []
    memory_time_values: list[float] = []
    expected_timed_total = 0.0
    cognitive_timed_correct = 0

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
        has_rt = rt is not None and rt >= 0
        if has_rt and rt is not None:
            all_time_values.append(rt)

        if domain == "memory_recall":
            if has_rt and rt is not None:
                memory_time_values.append(rt)
            source_question = _recall_source_question(q)
            question_number = int(q.get("number") or 0)
            stimulus = stimulus_by_number.get(source_question or -1)
            if stimulus is None:
                stimulus = MEMORY_STIMULI.get(question_number, str(correct_answer or ""))
            mem_score = score_memory(stimulus, user_answer)
            mem_score.update({
                "question": question_number,
                "source_question": source_question,
                "difficulty": difficulty,
            })
            memory_items.append(mem_score)

            recall_score = round(_clamp100(0.6 * float(mem_score["positional_accuracy"]) + 0.4 * float(mem_score["character_retention"])), 2)
            correct = bool(mem_score["exact_match"])
            earned = weight * (recall_score / 100.0)

            total_weight += weight
            if difficulty not in difficulty_stats:
                difficulty_stats[difficulty] = {"total": 0, "correct": 0, "answered": 0, "unanswered": 0}
            difficulty_stats[difficulty]["total"] += 1
            if answered:
                difficulty_stats[difficulty]["answered"] += 1
            else:
                difficulty_stats[difficulty]["unanswered"] += 1
            if correct:
                difficulty_stats[difficulty]["correct"] += 1
                correct_count += 1
            earned_weight += earned

            ds = domain_stats.setdefault(domain, {"earned": 0.0, "total": 0.0, "correct": 0, "count": 0, "answered": 0})
            ds["earned"] += earned
            ds["total"] += weight
            ds["count"] += 1
            if answered:
                ds["answered"] += 1
            if correct:
                ds["correct"] += 1

            per_question.append({
                "number": question_number,
                "question": q.get("question"),
                "options": q.get("options") or [],
                "correct_answer": correct_answer,
                "user_answer": user_answer if answered else None,
                "domain": domain,
                "difficulty": difficulty,
                "answered": answered,
                "correct": correct,
                "weightage": weight,
                "response_time_seconds": rt if has_rt else None,
                "memory": mem_score,
                "recall_score": recall_score,
                "earned_weight": round(earned, 3),
            })
            continue

        if has_rt and rt is not None:
            cognitive_time_values.append(rt)
            expected_timed_total += float(q.get("estimated_seconds") or 30)

        total_weight += weight
        if difficulty not in difficulty_stats:
            difficulty_stats[difficulty] = {"total": 0, "correct": 0, "answered": 0, "unanswered": 0}
        difficulty_stats[difficulty]["total"] += 1
        if answered:
            difficulty_stats[difficulty]["answered"] += 1
        else:
            difficulty_stats[difficulty]["unanswered"] += 1

        correct = bool(answered and _is_correct(user_answer, correct_answer))
        earned = weight if correct else 0.0
        if correct:
            correct_count += 1
            if has_rt and rt is not None:
                cognitive_correct_time_values.append(rt)
                cognitive_timed_correct += 1
        earned_weight += earned

        ds = domain_stats.setdefault(domain, {"earned": 0.0, "total": 0.0, "correct": 0, "count": 0, "answered": 0})
        ds["earned"] += earned
        ds["total"] += weight
        ds["count"] += 1
        if answered:
            ds["answered"] += 1
        if correct:
            ds["correct"] += 1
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
            "response_time_seconds": rt if has_rt else None,
        })

    overall_weighted = (100.0 * earned_weight / total_weight) if total_weight > 0 else 0.0
    traitence_iq_score = round(
        max(TRAITENCE_IQ_SCALE_MIN, min(TRAITENCE_IQ_SCALE_MAX, TRAITENCE_IQ_SCALE_MIN + 0.75 * overall_weighted)),
        1,
    )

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
            "unanswered": max(0, int(ds["count"]) - int(ds["answered"])),
            "accuracy_percent": round(_clamp100(100.0 * ds["correct"] / ds["count"]), 2) if ds["count"] else 0.0,
            "score_basis": "Weighted points earned divided by weighted points available in this domain.",
        }

    difficulty_accuracy: dict[str, Any] = {}
    for level in ("easy", "moderate", "hard"):
        st = difficulty_stats.get(level, {"total": 0, "correct": 0, "answered": 0, "unanswered": 0})
        total = int(st["total"])
        answered = int(st["answered"])
        difficulty_accuracy[level] = {
            "correct": int(st["correct"]),
            "answered": answered,
            "unanswered": int(st["unanswered"]),
            "answered_but_not_correct": max(0, answered - int(st["correct"])),
            "total": total,
            "accuracy_percent": round(100.0 * st["correct"] / total, 2) if total else 0.0,
            "answered_accuracy_percent": round(100.0 * st["correct"] / answered, 2) if answered else 0.0,
        }

    cognitive_total = sum(int(domain_stats.get(d, {}).get("count", 0)) for d in DOMAIN_LABELS if d != "memory_recall")
    cognitive_correct = sum(int(domain_stats.get(d, {}).get("correct", 0)) for d in DOMAIN_LABELS if d != "memory_recall")
    memory_total = len(memory_items)
    memory_exact = sum(1 for m in memory_items if m["exact_match"])
    overall_accuracy = (100.0 * correct_count / total_questions) if total_questions else 0.0
    cognitive_accuracy = (100.0 * cognitive_correct / cognitive_total) if cognitive_total else 0.0

    avg_all = _safe_mean(all_time_values)
    avg_correct = _safe_mean(cognitive_correct_time_values)
    avg_cognitive = _safe_mean(cognitive_time_values)
    avg_memory = _safe_mean(memory_time_values)
    total_all = sum(all_time_values) if all_time_values else None
    total_cognitive = sum(cognitive_time_values) if cognitive_time_values else None
    total_memory = sum(memory_time_values) if memory_time_values else None

    correct_per_minute = None
    efficiency_index = None
    timed_accuracy = None
    pace_ratio = None
    if total_cognitive and total_cognitive > 0:
        correct_per_minute = (cognitive_timed_correct / (total_cognitive / 60.0)) if cognitive_time_values else None
        timed_accuracy = 100.0 * cognitive_timed_correct / len(cognitive_time_values)
        pace_ratio = expected_timed_total / total_cognitive
        pace_factor = max(0.5, min(1.2, pace_ratio))
        efficiency_index = round(_clamp100(timed_accuracy * pace_factor), 2)

    ps_earned = ps_total = 0.0
    ps_correct = ps_count = 0
    for q in questions:
        if (q.get("difficulty") or "").lower() not in ("moderate", "hard"):
            continue
        w = float(q.get("weightage") or 1)
        ps_total += w
        ps_count += 1
        num = str(q.get("number"))
        if (q.get("domain") or "") == "memory_recall":
            # Memory recall uses partial-credit recall score (not exact string match).
            mem = next((m for m in memory_items if int(m.get("question") or 0) == int(q.get("number") or -1)), None)
            if mem is not None:
                recall_score = 0.6 * float(mem.get("positional_accuracy") or 0) + 0.4 * float(mem.get("character_retention") or 0)
                ps_earned += w * (_clamp100(recall_score) / 100.0)
                if mem.get("exact_match"):
                    ps_correct += 1
            continue
        ans = ans_by_num.get(num)
        if ans is not None and str(ans).strip() != "" and _is_correct(ans, q.get("answer")):
            ps_earned += w
            ps_correct += 1
    problem_solving = round(_clamp100(100.0 * ps_earned / ps_total), 2) if ps_total else 0.0

    domain_accs = [domain_scores[d]["accuracy_percent"] for d in DOMAIN_LABELS if d in domain_scores]
    consistency_score = None
    consistency_label = None
    consistency_formula = "100 minus twice the standard deviation of the domain accuracy percentages."
    if len(domain_accs) >= 2:
        mean_acc = sum(domain_accs) / len(domain_accs)
        variance = sum((x - mean_acc) ** 2 for x in domain_accs) / len(domain_accs)
        std = variance ** 0.5
        consistency_score = round(_clamp100(100.0 - (std * 2)), 2)
        if consistency_score >= 75:
            consistency_label = "Even profile across domains"
        elif consistency_score >= 50:
            consistency_label = "Moderately varied profile across domains"
        else:
            consistency_label = "Uneven profile across domains"

    memory_exercises = []
    for m in memory_items:
        memory_exercises.append({
            "exercise": m.get("key") or f"recall_{m['question']}",
            "question": m["question"],
            "source_question": m["source_question"],
            "target": m["target"],
            "response": m["response"],
            "character_retention_percent": m["character_retention"],
            "positional_accuracy_percent": m["positional_accuracy"],
            "ordered_characters_retained": m["ordered_characters_retained"],
            "correct_positions": m["correct_positions"],
            "omissions": m["omissions"],
            "insertions": m["insertions"],
            "exact_match": m["exact_match"],
            "entered": m["entered"],
            "target_length": m["target_length"],
            "response_length": m["response_length"],
        })
    if memory_exercises:
        avg_char_retention = round(sum(m["character_retention_percent"] for m in memory_exercises) / len(memory_exercises), 2)
        avg_pos_accuracy = round(sum(m["positional_accuracy_percent"] for m in memory_exercises) / len(memory_exercises), 2)
        sequential_memory = round(_clamp100(0.6 * avg_pos_accuracy + 0.4 * avg_char_retention), 2)
        memory_retention = round(avg_char_retention, 2)
    else:
        avg_char_retention = avg_pos_accuracy = sequential_memory = memory_retention = None

    ranked = sorted(
        [(d, domain_scores[d]["score"]) for d in DOMAIN_LABELS if domain_scores.get(d, {}).get("total_questions", 0) > 0],
        key=lambda x: x[1],
        reverse=True,
    )
    strengths = [{"domain": d, "label": DOMAIN_LABELS[d], "score": s} for d, s in ranked[:2]]
    improvements = [{"domain": d, "label": DOMAIN_LABELS[d], "score": s} for d, s in sorted(ranked, key=lambda x: x[1])[:2]]

    return {
        "engine": "traitence-iq-v1",
        "disclaimer": "This is a friendly snapshot of how you did on this set of questions — not a clinical score or a fixed measure of your abilities.",
        "traitence_iq": {
            "name": TRAITENCE_IQ_NAME,
            "score": traitence_iq_score,
            "scale_min": TRAITENCE_IQ_SCALE_MIN,
            "scale_max": TRAITENCE_IQ_SCALE_MAX,
            "formula": TRAITENCE_IQ_FORMULA,
            "basis": "Based on your weighted score across this set, including memory recall.",
            "note": "A personal Traitence score — a friendly snapshot, not a clinical measure.",
        },
        "overall": {
            "weighted_cognitive_score": round(_clamp100(overall_weighted), 2),
            "scale": "0-100",
            "score_basis": "Your score across the thinking and memory-recall questions (harder ones count a bit more).",
            "total_questions": total_questions,
            "cognitive_questions": cognitive_total,
            "memory_questions": memory_total,
            "answered": answered_count,
            "unanswered": total_questions - answered_count,
            "correct": correct_count,
            "answered_but_not_correct": max(0, answered_count - correct_count),
            "cognitive_correct": cognitive_correct,
            "memory_exact_matches": memory_exact,
        },
        "domains": domain_scores,
        "memory": {
            "memory_retention_percent": memory_retention,
            "sequential_memory_score": sequential_memory,
            "average_character_retention_percent": avg_char_retention,
            "average_positional_accuracy_percent": avg_pos_accuracy,
            "retention_formula": "Average of character-retention percentages across the recall exercises.",
            "sequential_memory_formula": MEMORY_SCORE_FORMULA,
            "character_retention_basis": "Longest ordered run of target characters preserved, divided by target length.",
            "positional_accuracy_basis": "Characters entered in their original position, divided by target length.",
            "exercises": memory_exercises,
            "note": "A small snapshot from three short recall exercises — just for this attempt.",
        },
        "accuracy": {
            "overall_accuracy_percent": round(_clamp100(overall_accuracy), 2),
            "overall_accuracy_basis": "How many you got right out of all the questions (including memory recall).",
            "cognitive_accuracy_percent": round(_clamp100(cognitive_accuracy), 2),
            "cognitive_accuracy_basis": "How many thinking questions you got right (skipped ones just don't add points).",
            "difficulty_wise_accuracy": difficulty_accuracy,
            "difficulty_accuracy_basis": "How you did at each difficulty level (skipped ones don't add points).",
        },
        "timing": {
            "average_response_time_seconds": round(avg_all, 2) if avg_all is not None else None,
            "average_cognitive_response_time_seconds": round(avg_cognitive, 2) if avg_cognitive is not None else None,
            "average_correct_response_time_seconds": round(avg_correct, 2) if avg_correct is not None else None,
            "average_memory_response_time_seconds": round(avg_memory, 2) if avg_memory is not None else None,
            "total_response_time_seconds": round(total_all, 2) if total_all is not None else None,
            "total_cognitive_response_time_seconds": round(total_cognitive, 2) if total_cognitive is not None else None,
            "total_memory_response_time_seconds": round(total_memory, 2) if total_memory is not None else None,
            "questions_with_timing": len(all_time_values),
            "cognitive_questions_with_timing": len(cognitive_time_values),
            "memory_questions_with_timing": len(memory_time_values),
            "note": "A simple note on your pace for this attempt (thinking and memory timed separately). Going faster or slower doesn't mean better or worse.",
        },
        "cognitive_efficiency": {
            "efficiency_index": efficiency_index,
            "correct_per_minute": round(correct_per_minute, 3) if correct_per_minute is not None else None,
            "timed_cognitive_accuracy_percent": round(timed_accuracy, 2) if timed_accuracy is not None else None,
            "pace_ratio": round(pace_ratio, 3) if pace_ratio is not None else None,
            "formula": EFFICIENCY_FORMULA,
            "correct_per_minute_basis": "How many thinking questions you got right per minute (just a pace snapshot).",
            "note": "A gentle snapshot of pace and accuracy together — not a measure of ability or speed.",
        },
        "problem_solving": {
            "score": problem_solving,
            "correct": ps_correct,
            "total_questions": ps_count,
            "earned_weight": round(ps_earned, 3),
            "total_weight": round(ps_total, 3),
            "basis": "Weighted performance on moderate and hard items, including memory-recall items (0-100).",
        },
        "consistency": {
            "score": consistency_score,
            "label": consistency_label,
            "formula": consistency_formula,
            "note": "Descriptive evenness of accuracy across cognitive domains; not a clinically validated metric.",
        },
        "strengths": strengths,
        "areas_for_improvement": improvements,
        "per_question": per_question,
    }

