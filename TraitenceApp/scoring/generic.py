from __future__ import annotations

from typing import Any


def compute_generic_scores(questions: list[dict[str, Any]], answers: dict[str, Any], response_times: dict[str, Any] | None = None) -> dict[str, Any]:
    response_times = response_times or {}
    ans = {str(k): v for k, v in (answers or {}).items()}
    times: dict[str, float] = {}
    for k, v in (response_times or {}).items():
        try:
            times[str(k)] = float(v)
        except (TypeError, ValueError):
            pass

    domain_stats: dict[str, dict[str, float]] = {}
    total = len(questions)
    answered = 0
    correct_count = 0
    correct_total = 0
    per_question = []

    for q in questions:
        num = str(q.get("number"))
        domain = q.get("domain") or "general"
        ua = ans.get(num)
        is_answered = ua is not None and str(ua).strip() != ""
        if is_answered:
            answered += 1
        rt = times.get(num)
        item: dict[str, Any] = {
            "number": q.get("number"),
            "question": q.get("question"),
            "options": q.get("options") or [],
            "option_scores": q.get("option_scores"),
            "domain": domain,
            "difficulty": q.get("difficulty"),
            "user_answer": ua if is_answered else None,
            "response_time_seconds": rt,
        }

        correct_answer = q.get("answer")
        option_scores = q.get("option_scores")

        if correct_answer not in (None, ""):
            # objective / has correct answer
            correct_total += 1
            is_correct = is_answered and str(ua).strip().lower() == str(correct_answer).strip().lower()
            if is_correct:
                correct_count += 1
            item["correct_answer"] = correct_answer
            item["correct"] = is_correct
            ds = domain_stats.setdefault(domain, {"earned": 0.0, "max": 0.0, "count": 0, "answered": 0})
            ds["max"] += 1
            ds["count"] += 1
            if is_answered:
                ds["answered"] += 1
            if is_correct:
                ds["earned"] += 1
        elif isinstance(option_scores, list) and q.get("options"):
            # scored MCQ (personality/behavioral) - option_scores aligned to options
            options = q.get("options") or []
            selected_score = None
            if is_answered:
                try:
                    idx = options.index(ua)
                except ValueError:
                    idx = None
                if idx is not None and idx < len(option_scores):
                    selected_score = option_scores[idx]
            # determine max possible (ignore None/NA)
            valid = [s for s in option_scores if isinstance(s, (int, float))]
            max_s = max(valid) if valid else 1
            min_s = min(valid) if valid else 0
            item["selected_score"] = selected_score
            item["min_score"] = min_s
            item["max_score"] = max_s
            ds = domain_stats.setdefault(domain, {"earned": 0.0, "max": 0.0, "count": 0, "answered": 0})
            ds["count"] += 1
            if is_answered and isinstance(selected_score, (int, float)):
                ds["answered"] += 1
                # normalize to 0-1
                rng = (max_s - min_s) if max_s != min_s else 1
                ds["earned"] += (float(selected_score) - min_s) / rng
                ds["max"] += 1
            elif is_answered:
                # NA selected - don't penalize
                pass
            else:
                ds["max"] += 1
        else:
            # no scoring info; track completion only
            ds = domain_stats.setdefault(domain, {"earned": 0.0, "max": 0.0, "count": 0, "answered": 0})
            ds["count"] += 1
            if is_answered:
                ds["answered"] += 1
                ds["earned"] += 1
            ds["max"] += 1

        per_question.append(item)

    domains = {}
    for domain, st in domain_stats.items():
        mx = st["max"] if st["max"] > 0 else 0
        score = round((st["earned"] / mx) * 100, 2) if mx > 0 else 0.0
        domains[domain] = {
            "label": domain.replace("_", " ").title(),
            "score": score,
            "answered": int(st["answered"]),
            "total_questions": int(st["count"]),
        }

    overall = round(sum(d["score"] for d in domains.values()) / len(domains), 2) if domains else 0.0
    if correct_total > 0:
        overall = round((correct_count / correct_total) * 100, 2)

    return {
        "engine": "traitence-generic-v1",
        "overall": {
            "score": overall,
            "total_questions": total,
            "answered": answered,
            "unanswered": total - answered,
            "correct": correct_count if correct_total else None,
            "correct_total": correct_total if correct_total else None,
        },
        "domains": domains,
        "per_question": per_question,
    }
