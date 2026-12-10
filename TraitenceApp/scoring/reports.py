from __future__ import annotations

import json
import re
import zlib
from pathlib import Path
from typing import Any
from urllib import error, request

from django.conf import settings

from .trait_meta import NEGATIVE, NEUTRAL, is_bipolar, orientation_for


def _base_url() -> str:
    return getattr(settings, "OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def _primary_model() -> str:
    return getattr(settings, "OLLAMA_MODEL", "gemma3:1b")


def _fallback_model() -> str:
    return getattr(settings, "OLLAMA_FALLBACK_MODEL", "gemma3:1b")


def load_module_definition(module_code: str) -> dict[str, Any]:
    key = (module_code or "").strip().upper()
    if not key:
        return {}
    report_dir = Path(settings.BASE_DIR) / "Modules_Report"
    path = report_dir / f"{key}_results.json"
    if not path.exists():
        match = next((p for p in report_dir.glob("*.json") if p.stem.upper() == f"{key}_RESULTS"), None)
        if not match:
            return {}
        path = match
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _band(score: float) -> str:
    if score >= 67:
        return "high"
    if score <= 40:
        return "low"
    return "balanced"


def _clean_times(response_times: dict[str, Any] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in (response_times or {}).items():
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            continue
        if seconds >= 0:
            out[str(key)] = round(seconds, 1)
    return out


def summarize_timing(questions: list[dict[str, Any]], response_times: dict[str, Any] | None) -> dict[str, Any]:
    times = _clean_times(response_times)
    per_question: list[dict[str, Any]] = []
    domain_values: dict[str, list[float]] = {}
    for question in questions:
        number = str(question.get("number"))
        domain = question.get("domain") or "general"
        seconds = times.get(number)
        per_question.append({"number": question.get("number"), "domain": domain, "seconds": seconds})
        if seconds is not None:
            domain_values.setdefault(domain, []).append(seconds)

    answered_times = [item["seconds"] for item in per_question if item["seconds"] is not None]
    total = round(sum(answered_times), 1)
    average = round(total / len(answered_times), 1) if answered_times else 0.0
    domain_averages = {
        domain: {
            "average_seconds": round(sum(values) / len(values), 1),
            "questions": len(values),
        }
        for domain, values in domain_values.items()
        if values
    }
    slowest = sorted(domain_averages.items(), key=lambda item: item[1]["average_seconds"], reverse=True)

    return {
        "total_seconds": total,
        "average_seconds": average,
        "fastest_seconds": min(answered_times) if answered_times else None,
        "slowest_seconds": max(answered_times) if answered_times else None,
        "answered_questions": len(answered_times),
        "per_question": per_question,
        "domain_averages": domain_averages,
        "slowest_domains": [domain for domain, _ in slowest[:3]],
    }


def build_response_grounding(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    answer_map = {str(k): v for k, v in (answers or {}).items()}
    domain_labels = {
        domain: (data or {}).get("label") or str(domain).replace("_", " ").title()
        for domain, data in (result.get("domains") or {}).items()
    }
    stats: dict[str, dict[str, Any]] = {}
    examples: dict[str, list[str]] = {}

    for question in questions:
        number = str(question.get("number"))
        domain = question.get("domain") or "general"
        selected = answer_map.get(number)
        entry = stats.setdefault(
            domain,
            {"answered": 0, "total": 0, "high": 0, "low": 0, "mid": 0, "positions": []},
        )
        entry["total"] += 1
        if selected is None or str(selected).strip() == "":
            continue
        entry["answered"] += 1

        options = question.get("options") or []
        scores = question.get("option_scores")
        normalized = None
        if isinstance(scores, list) and options and selected in options:
            try:
                index = options.index(selected)
            except ValueError:
                index = None
            if index is not None and index < len(scores) and isinstance(scores[index], (int, float)):
                valid = [value for value in scores if isinstance(value, (int, float))]
                if valid:
                    low, high = min(valid), max(valid)
                    span = (high - low) or 1
                    normalized = (float(scores[index]) - low) / span
        if normalized is None:
            continue

        entry["positions"].append(normalized)
        if normalized >= 0.66:
            entry["high"] += 1
        elif normalized <= 0.34:
            entry["low"] += 1
        else:
            entry["mid"] += 1
        if len(examples.setdefault(domain, [])) < 2:
            examples[domain].append(str(selected))

    notes: list[str] = []
    domain_stats: dict[str, dict[str, Any]] = {}
    for domain, entry in stats.items():
        if not entry["answered"]:
            continue
        label = domain_labels.get(domain, str(domain).replace("_", " ").title())
        average = (
            sum(entry["positions"]) / len(entry["positions"]) if entry["positions"] else None
        )
        sample = examples.get(domain) or []
        parts = [f"{entry['answered']}/{entry['total']} answered"]
        if entry["high"] or entry["low"] or entry["mid"]:
            parts.append(
                f"{entry['high']} leaned high-end, {entry['low']} leaned low-end, {entry['mid']} middle"
            )
        if average is not None:
            parts.append(f"average response position {average:.2f}/1.00 (0=low end, 1=high end)")
        if sample:
            parts.append("example selections: " + "; ".join(f'"{value}"' for value in sample))
        notes.append(f"{label} ({domain}): " + ", ".join(parts) + ".")
        domain_stats[domain] = {
            "label": label,
            "answered": entry["answered"],
            "total": entry["total"],
            "high": entry["high"],
            "low": entry["low"],
            "mid": entry["mid"],
            "average_position": average,
            "examples": sample,
        }

    return {"domain_notes": notes, "domain_stats": domain_stats}


def _build_dimensions(
    module_def: dict[str, Any],
    result: dict[str, Any],
    grounding: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    module_code = (module_def.get("module") or "").strip().upper()
    params = {p.get("domain"): p for p in (module_def.get("parameters") or []) if isinstance(p, dict)}
    domains = result.get("domains") or {}
    dimensions: list[dict[str, Any]] = []
    for domain, data in domains.items():
        param = params.get(domain) or {}
        score = round(float((data or {}).get("score") or 0), 1)
        band = _band(score)
        label = param.get("label") or (data or {}).get("label") or str(domain).replace("_", " ").title()
        orientation = orientation_for(module_code, domain)
        bipolar = is_bipolar(module_code, domain)
        low_pole = param.get("low") or f"Lower {label.lower()}"
        high_pole = param.get("high") or f"Higher {label.lower()}"
        if band == "high":
            reference = high_pole
        elif band == "low":
            reference = low_pole
        else:
            reference = f"A balanced, flexible pattern in {label.lower()}."

        if orientation == NEGATIVE:
            if band == "high":
                behavioral = (
                    f"Your answers endorse {label.lower()} more than the low end of this scale: "
                    f"{reference} That describes what you reported, not a verdict about you."
                )
                blind = (
                    f"When this pattern is strong, the practical cost usually appears in trust, "
                    "repair and how safe others feel. Watch for moments where it looks efficient now "
                    "but becomes expensive later."
                )
                implications = (
                    "In work and personal life this can strain collaboration and make honest feedback "
                    "harder to hear. The useful question is where to catch it earlier, not how to do "
                    "more of it."
                )
                extra_exercise = (
                    f"Name one recurring situation where {label.lower()} shows up, then write the "
                    "transparent alternative you would use next time."
                )
            elif band == "low":
                behavioral = (
                    f"Your answers endorse {label.lower()} less than the high end of this scale: "
                    f"{reference} On this scale, lower endorsement is usually the more protective end."
                )
                blind = (
                    "The low end is generally protective, but it can become passive avoidance if you "
                    "dodge necessary, honest friction. The aim is transparency, not conflict avoidance."
                )
                implications = (
                    "This profile usually supports trust and cooperation. Keep it conscious in "
                    "high-pressure moments when shortcuts look tempting."
                )
                extra_exercise = (
                    "Pick one high-pressure moment this week and rehearse a transparent sentence you "
                    "can use instead of the shortcut."
                )
            else:
                behavioral = (
                    f"Your answers land mid-scale on {label.lower()}: {reference} This suggests the "
                    "pattern is context-dependent rather than a fixed default."
                )
                blind = (
                    "Mid-scale endorsement is not automatically safe; it can drift upward under "
                    "pressure, fatigue or competition. Naming the situations where it rises is the "
                    "useful step."
                )
                implications = (
                    "You can adapt here, but drifting without noticing is the main risk. A short "
                    "pre-decision check protects trust."
                )
                extra_exercise = (
                    f"List two situations where {label.lower()} rises for you, and decide in advance "
                    "what you will do differently in each."
                )
        elif orientation == NEUTRAL:
            if band == "high":
                behavioral = (
                    f"Your answers lean toward the higher end here: {reference} Both ends of this "
                    "dimension are legitimate; this describes a preference, not a better or worse setting."
                )
                blind = (
                    "Any strong preference can narrow options. The trade-off is worth naming rather "
                    "than treating the other end as a deficit."
                )
                implications = (
                    "In work and life this preference will fit some environments better than others. "
                    "Choose contexts deliberately rather than forcing a fit."
                )
                extra_exercise = (
                    f"Describe the setting where the high end of {label.lower()} works best, then name "
                    "one situation where the other end would serve you better."
                )
            elif band == "low":
                behavioral = (
                    f"Your answers lean toward the lower end here: {reference} Both ends of this "
                    "dimension are legitimate; this describes a preference, not a deficit."
                )
                blind = (
                    "Preferences only read as deficits when they are treated as universal standards. "
                    "They are not."
                )
                implications = (
                    "This preference will suit some roles and relationships better than others. The "
                    "useful move is choosing contexts that fit rather than self-correcting."
                )
                extra_exercise = (
                    f"Describe the setting where the lower end of {label.lower()} works best, then name "
                    "one situation where leaning the other way would help."
                )
            else:
                behavioral = (
                    f"Your answers sit in the middle of this dimension: {reference} You draw on both "
                    "ends rather than defaulting to one."
                )
                blind = (
                    "The middle can be flexible, but it can also mean the preference stays unnamed. "
                    "Naming it makes choices easier."
                )
                implications = (
                    "Mid-scale preferences give you range. Decide deliberately where you want to lean "
                    "instead of waiting for the situation to decide."
                )
                extra_exercise = (
                    f"Choose two contrasting settings and state in advance which end of {label.lower()} "
                    "you will use in each."
                )
        else:  # positive
            if band == "high":
                behavioral = (
                    f"Your answers lean toward the high end here: {reference} In practice this usually "
                    "means you reach for this quality when you have a choice."
                )
                blind = (
                    f"The overuse risk is leaning on {label.lower()} so heavily that competing needs "
                    "get under-weighted."
                )
                implications = (
                    f"This is often an asset where {label.lower()} is rewarded. The balance is pairing "
                    "it with rest and other priorities."
                )
                extra_exercise = (
                    f"Choose one situation where you will deliberately temper {label.lower()} to make "
                    "room for another need."
                )
            elif band == "low":
                behavioral = (
                    f"Your answers lean toward the low end here: {reference} In practice this usually "
                    "means you rely on it less, or only when the context clearly demands it."
                )
                blind = (
                    f"The trade-off is that {label.lower()} can be neglected in situations where a "
                    "small amount would materially help."
                )
                implications = (
                    "You may contribute through other strengths. The useful move is selective practice, "
                    "not wholesale change."
                )
                extra_exercise = (
                    f"Choose the smallest recurring situation where the low end of {label.lower()} "
                    "costs you, and apply the action above there."
                )
            else:
                behavioral = (
                    f"Your answers sit mid-range here: {reference} This suggests you draw on this "
                    "quality flexibly rather than defaulting to an extreme."
                )
                blind = (
                    "The middle is flexible, but it can stay undefined. Naming when to lean in makes it "
                    "intentional."
                )
                implications = (
                    f"You can adapt {label.lower()} to context. Deciding when to lean in versus step "
                    "back makes it deliberate."
                )
                extra_exercise = (
                    f"Choose two contrasting situations and decide in advance where to lean into "
                    f"{label.lower()} and where to hold back."
                )

        stat = ((grounding or {}).get("domain_stats") or {}).get(domain)
        if stat and stat.get("answered"):
            lean_parts: list[str] = []
            if stat.get("high"):
                lean_parts.append(f"{stat['high']} toward the high end")
            if stat.get("low"):
                lean_parts.append(f"{stat['low']} toward the low end")
            if stat.get("mid"):
                lean_parts.append(f"{stat['mid']} in the middle")
            if lean_parts:
                behavioral = (
                    behavioral.rstrip()
                    + f" Across the {stat['answered']} of {stat['total']} items you answered here, "
                    + ", ".join(lean_parts)
                    + "."
                )
            if stat.get("examples"):
                behavioral += (
                    f" A response like \u201c{stat['examples'][0]}\u201d shows this leaning in action."
                )

        starter = param.get("action") or ""
        reference_text = reference.rstrip(".")
        reference_clause = (
            reference_text[:1].lower() + reference_text[1:] if reference_text else label.lower()
        )
        exercises = [part for part in (starter, extra_exercise) if part]
        dimensions.append(
            {
                "domain": domain,
                "label": label,
                "score": score,
                "band": band,
                "orientation": orientation,
                "bipolar": bipolar,
                "poles": {"low": low_pole, "high": high_pole},
                "reference": reference,
                "meaning": f"In this assessment, {label.lower()} reflects {reference_clause}.",
                "behavioral_tendencies": behavioral,
                "potential_blind_spots": blind,
                "professional_personal_implications": implications,
                "development_exercises": "  ".join(
                    f"{index}) {text}" for index, text in enumerate(exercises, start=1)
                ),
                "interpretation": behavioral,
                "action": starter or extra_exercise,
            }
        )
    dimensions.sort(key=lambda item: item["score"], reverse=True)
    return dimensions


def _build_insights(module_def: dict[str, Any], dimensions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_domain = {dim["domain"]: dim for dim in dimensions}
    insights: list[dict[str, Any]] = []
    for item in module_def.get("insights") or []:
        if not isinstance(item, dict):
            continue
        domains = item.get("domains") or []
        present = [by_domain[domain] for domain in domains if domain in by_domain]
        label = item.get("label") or "Key pattern"
        guidance = (item.get("interpretation") or "").strip()
        variant = zlib.crc32((item.get("key") or label).encode("utf-8")) % 3

        if present:
            scores_text = ", ".join(f"{dim['label'].lower()} ({dim['score']}/100)" for dim in present)
            stronger = [dim for dim in present if dim["band"] == "high"]
            quieter = [dim for dim in present if dim["band"] == "low"]
            if stronger and quieter:
                options = (
                    f"{scores_text} pull in different directions. {stronger[0]['label']} is the "
                    f"stronger signal while {quieter[0]['label']} is quieter, so {label.lower()} may "
                    "look uneven from the outside.",
                    f"The gap is the story here: {scores_text}. Expect {label.lower()} to depend on "
                    "which of these is active in a given setting.",
                    f"These parts of your profile disagree in emphasis: {scores_text}. That split is "
                    "worth watching rather than smoothing over.",
                )
                insight = options[variant]
            elif stronger and len(stronger) == len(present):
                options = (
                    f"{scores_text} both sit in the stronger range, so {label.lower()} is likely to "
                    "show up consistently.",
                    f"With {scores_text}, the two move together at the higher end, so expect "
                    f"{label.lower()} to be stable across settings.",
                    f"{scores_text} rise together, which makes {label.lower()} a consistent theme "
                    "rather than a one-off.",
                )
                insight = options[variant]
            elif quieter and len(quieter) == len(present):
                options = (
                    f"{scores_text} both sit in the quieter range, so {label.lower()} is currently "
                    "lighter in your profile.",
                    f"At the lower end, {scores_text}, {label.lower()} looks like a background theme "
                    "rather than a driver.",
                    f"{scores_text} stay low, which suggests {label.lower()} is not a strong current.",
                )
                insight = options[variant]
            else:
                options = (
                    f"{scores_text} are close together, so {label.lower()} looks flexible rather than "
                    "fixed.",
                    f"With {scores_text}, the balance suggests {label.lower()} shifts with context.",
                    f"{scores_text} sit near each other; expect {label.lower()} to depend on the "
                    "situation rather than a default.",
                )
                insight = options[variant]
            if guidance:
                insight = f"{insight} {guidance}"
        else:
            insight = guidance or f"{label} is shaped by the dimensions above."

        actions = [dim.get("action") for dim in present if dim.get("action")]
        if len(actions) >= 2:
            action = (
                f"Compare {present[0]['label'].lower()} ({present[0]['score']}/100) with "
                f"{present[1]['label'].lower()} ({present[1]['score']}/100) in one real situation "
                f"this week, then try: {actions[0]}  Also: {actions[1]}"
            )
        elif actions:
            action = actions[0]
        else:
            action = guidance or (
                "Pick one recent situation and note which of these dimensions most shaped your "
                "response, then choose a single concrete adjustment."
            )

        insights.append(
            {
                "key": item.get("key"),
                "label": label,
                "title": label,
                "domains": domains,
                "insight": insight,
                "interpretation": insight,
                "action": action,
            }
        )
    return insights


def _timing_note(timing: dict[str, Any]) -> str:
    total = timing.get("total_seconds") or 0
    average = timing.get("average_seconds") or 0
    answered = timing.get("answered_questions") or 0
    if not answered:
        return "Response timing was not available, so this report focuses on your answers."
    return (
        f"You spent about {total:g} seconds in total, averaging {average:g} seconds across "
        f"{answered} timed questions. Pacing is only a soft signal of how deliberate your "
        "responding was, not a measure of ability."
    )


def _template_report(
    module_def: dict[str, Any],
    result: dict[str, Any],
    timing: dict[str, Any],
    grounding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    name = module_def.get("name") or "assessment"
    dimensions = _build_dimensions(module_def, result, grounding)
    insights = _build_insights(module_def, dimensions)
    overall = round(float(((result.get("overall") or {}).get("score") or 0)), 1)

    if dimensions:
        top = dimensions[0]
        bottom = dimensions[-1]
        summary = (
            f"On the {name} assessment your strongest theme is {top['label'].lower()} "
            f"({top['score']}/100), and {bottom['label'].lower()} ({bottom['score']}/100) is the "
            f"quietest. The overall score from your answers is {overall}/100. Treat this as a "
            "descriptive snapshot of how you responded, not a fixed label or a ranking."
        )
    else:
        summary = (
            f"Your {name} overall score is {overall}/100. Treat this as a descriptive snapshot "
            "of how you responded rather than a fixed label."
        )

    return {
        "summary": summary,
        "timing_note": _timing_note(timing),
        "dimensions": dimensions,
        "insights": insights,
    }


def _build_prompt(
    module_def: dict[str, Any],
    module_code: str,
    result: dict[str, Any],
    timing: dict[str, Any],
    dimensions: list[dict[str, Any]],
    insights: list[dict[str, Any]],
    response_grounding: dict[str, Any] | None = None,
) -> str:
    name = module_def.get("name") or module_code
    overall = round(float(((result.get("overall") or {}).get("score") or 0)), 1)
    response_grounding = response_grounding or {}
    lines: list[str] = [
        "You are a warm, precise report writer for Traitence.",
        f'Write a personalised, research-informed interpretation for the "{name}" ({module_code}) assessment. This is NOT IQ.',
        "Hard rules:",
        '- Address the reader as "you". Be specific, supportive, non-judgemental, and avoid vague filler.',
        "- Do NOT diagnose, do NOT claim clinical conditions, do NOT claim IQ/percentiles/rankings, do NOT invent unsupported composite scores.",
        "- Base every claim only on the supplied scores, bands, module definitions, and response-grounding notes. Do not infer personality from response times.",
        "- Timing may only appear in timing_note as a soft pacing note (deliberate/rushed feel) if useful; never imply speed = ability.",
        "- Do NOT repeat the same sentence structure across dimensions. Vary wording. Be concrete to THIS module and THESE responses.",
        "- Do NOT output internal instructions or meta text.",
        "- Return ONLY JSON matching the schema. No markdown, no code fences.",
        "",
        "Orientation rules (use the orientation field on each dimension):",
        "- orientation=positive: higher scores indicate more of an adaptive practice; build it, but stay specific.",
        "- orientation=negative: higher scores indicate more of a pattern that tends to carry costs. NEVER encourage more of it. Frame recommendations as awareness, safeguards, mitigation and repair.",
        "- orientation=neutral: both ends are legitimate. Recommend intentional trade-offs and context fit, not 'improvement'.",
        "- When bipolar=true, the two poles are meaningful; do not treat one end as a deficit.",
        "",
        "Anti-generic rules:",
        '- Never use stock phrases such as "notice one situation this week", "small deliberate change", "step outside your comfort zone", "set SMART goals", "practice mindfulness" (unless the dimension is specifically about that practice), "high/low" as a stand-alone verdict, or "you are a [type]".',
        "- Every development_exercises entry must name the specific trait and this score band, and must differ in form from the other dimensions.",
        "- For negative-orientation dimensions, development_exercises are management/safeguard steps, not growth steps.",
        "",
        "Schema (use these exact keys):",
        '{"summary": "4-6 sentences, personalised to this module and the score pattern", '
        '"timing_note": "1-2 sentences only if timing data exists, else empty string", '
        '"dimensions": [{"domain": "...", "meaning": "1-2 sentences: what this dimension means in this module", '
        '"behavioral_tendencies": "2-3 sentences: response-grounded tendencies you see from the answers/patterns", '
        '"potential_blind_spots": "1-2 sentences: plausible blind spots or trade-offs for this score/band", '
        '"professional_personal_implications": "1-2 sentences: relevant work/study/life implications (non-clinical)", '
        '"development_exercises": "2-3 concrete, actionable steps tailored to this dimension, orientation and band (numbered or semicolon-separated in text)"}], '
        '"insights": [{"key": "...", "title": "short title", "insight": "2-4 sentences: meaningful cross-dimensional pattern grounded in these scores", '
        '"action": "1-2 concrete next steps"}]}',
        "",
        f"Only use these numerical values from the assessment data: overall {overall}/100 and the per-dimension scores listed below.",
        "",
        f"Overall score (from data): {overall}/100",
    ]

    meta = result.get("overall") or {}
    lines.append(
        "Completion (from data): "
        f"{meta.get('answered', timing.get('answered_questions', 0))} of {meta.get('total_questions', '?')} answered."
    )
    total_s = timing.get("total_seconds")
    avg_s = timing.get("average_seconds")
    if timing.get("answered_questions"):
        lines.append(
            "Timing (from data, soft context only): "
            f"total {total_s}s, average {avg_s}s/question, fastest {timing.get('fastest_seconds')}s, slowest {timing.get('slowest_seconds')}s."
        )
        if timing.get("slowest_domains"):
            lines.append("Slowest-average domains by time (context only, do not infer ability): " + ", ".join(timing["slowest_domains"]))
    else:
        lines.append("Timing (from data): not available; set timing_note to empty string.")

    if response_grounding.get("domain_notes"):
        lines.append("")
        lines.append("Response-grounding notes (use these to stay specific; do not invent beyond them):")
        for note in response_grounding["domain_notes"]:
            lines.append(f"- {note}")

    lines.append("")
    lines.append("Dimensions (from data):")
    for dim in dimensions:
        poles = dim.get("poles") or {}
        lines.append(
            f"- domain={dim['domain']} | label={dim['label']} | score={dim['score']}/100 | "
            f"band={dim['band']} | orientation={dim.get('orientation', 'positive')} | "
            f"bipolar={str(bool(dim.get('bipolar'))).lower()} | "
            f"low pole: {poles.get('low') or ''} | high pole: {poles.get('high') or ''} | "
            f"suggested starter action: {dim.get('action') or ''}"
        )

    if insights:
        lines.append("")
        lines.append("Cross-domain insight prompts (produce one insight object per key, grounded in the score pattern above):")
        definition_by_key = {
            str(item.get("key")): item
            for item in (module_def.get("insights") or [])
            if isinstance(item, dict)
        }
        for insight in insights:
            domains = ", ".join(insight.get("domains") or [])
            definition = definition_by_key.get(str(insight.get("key"))) or {}
            focus = definition.get("interpretation") or ""
            lines.append(
                f"- key={insight['key']} | title hint={insight.get('label') or ''} | domains=[{domains}] | "
                f"focus={focus}"
            )

    lines.append("")
    lines.append(
        "Output JSON only. For each dimension include all five fields. "
        "development_exercises must be practical and specific to the trait, orientation and band, not generic platitudes. "
        "Write a fresh summary and fresh insight prose that is specific to this module; do not reuse boilerplate."
    )
    return "\n".join(lines)


def _call_ollama(prompt: str, model: str, timeout: int, num_predict: int = 900) -> str:
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.35, "num_predict": num_predict},
        }
    ).encode("utf-8")
    req = request.Request(
        f"{_base_url()}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return (body.get("response") or "").strip()
    except (error.URLError, error.HTTPError, TimeoutError, OSError, ValueError):
        return ""


def _parse_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _merge_ai_report(base: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    report = dict(base)
    summary = parsed.get("summary")
    if isinstance(summary, str) and summary.strip():
        report["summary"] = summary.strip()
    timing_note = parsed.get("timing_note")
    if isinstance(timing_note, str) and timing_note.strip():
        report["timing_note"] = timing_note.strip()

    parsed_dims = {
        str(item.get("domain")): item
        for item in (parsed.get("dimensions") or [])
        if isinstance(item, dict) and item.get("domain")
    }
    text_fields = (
        "meaning",
        "behavioral_tendencies",
        "potential_blind_spots",
        "professional_personal_implications",
        "development_exercises",
        "interpretation",
        "action",
    )
    merged_dims: list[dict[str, Any]] = []
    for dim in base.get("dimensions", []):
        item = dict(dim)
        override = parsed_dims.get(str(dim.get("domain")))
        if override:
            for field in text_fields:
                value = override.get(field)
                if isinstance(value, str) and value.strip():
                    item[field] = value.strip()
            if item.get("behavioral_tendencies") and not override.get("interpretation"):
                item["interpretation"] = item["behavioral_tendencies"]
        merged_dims.append(item)
    report["dimensions"] = merged_dims

    parsed_insights = {
        str(item.get("key")): item
        for item in (parsed.get("insights") or [])
        if isinstance(item, dict) and item.get("key")
    }
    merged_insights: list[dict[str, Any]] = []
    for insight in base.get("insights", []):
        item = dict(insight)
        override = parsed_insights.get(str(insight.get("key")))
        if override:
            title = override.get("title")
            if isinstance(title, str) and title.strip():
                item["title"] = title.strip()
            text = override.get("insight") or override.get("interpretation")
            if isinstance(text, str) and text.strip():
                item["insight"] = text.strip()
                item["interpretation"] = text.strip()
            action = override.get("action")
            if isinstance(action, str) and action.strip():
                item["action"] = action.strip()
        merged_insights.append(item)
    report["insights"] = merged_insights

    return report


def _generate_with_ollama(prompt: str) -> tuple[dict[str, Any] | None, str]:
    primary = _primary_model()
    fallback = _fallback_model()
    attempts = [
        (primary, 200),
        (fallback, 120),
    ]
    for model, timeout in attempts:
        text = _call_ollama(prompt, model, timeout)
        parsed = _parse_json_object(text)
        if parsed:
            return parsed, model
    return None, ""


def _generate_short_with_ollama(prompt: str) -> dict[str, Any] | None:
    for model, timeout in ((_primary_model(), 60), (_fallback_model(), 45)):
        text = _call_ollama(prompt, model, timeout, num_predict=360)
        parsed = _parse_json_object(text)
        if parsed:
            return parsed
    return None


def _short_description_lines(module_name: str, result: dict[str, Any], report: dict[str, Any]) -> list[str]:
    dimensions = [item for item in (report.get("dimensions") or []) if isinstance(item, dict)]
    dimensions.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    overall = round(float(((result.get("overall") or {}).get("score") or 0)), 1)
    name = module_name or report.get("module_name") or "this assessment"
    lines = [f"{name}: overall {overall}/100 based on the answers you gave."]
    if dimensions:
        top = dimensions[0]
        lines.append(f"Strongest theme: {top.get('label') or top.get('domain')} at {round(float(top.get('score') or 0), 1)}/100.")
        if len(dimensions) > 1:
            bottom = dimensions[-1]
            lines.append(f"Quietest theme: {bottom.get('label') or bottom.get('domain')} at {round(float(bottom.get('score') or 0), 1)}/100.")
        else:
            lines.append("The report maps the dimension scores from the answers you submitted.")
    else:
        lines.append("The report maps the dimension scores from the answers you submitted.")
        lines.append("Compare this snapshot with later attempts to see how your pattern shifts.")
    insights = [item for item in (report.get("insights") or []) if isinstance(item, dict)]
    lead = insights[0].get("title") or insights[0].get("label") if insights else None
    lines.append(f"Cross-cutting pattern: {lead}." if lead else "Use this as a conversation starter, not a fixed conclusion.")
    lines.append("A reflective snapshot of self-reported answers, not a diagnosis or fixed label.")
    unique: list[str] = []
    for line in lines:
        if line and line not in unique:
            unique.append(line)
    return unique[:5]


def _normalize_short_description(text: str, fallback: list[str]) -> str:
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", raw).strip().strip("\"'")
        if line:
            lines.append(line)
    lines = lines[:5]
    for line in fallback:
        if len(lines) >= 5:
            break
        if line and line not in lines:
            lines.append(line)
    return "\n".join(lines[:5])


def _raw_answer_digest(result: dict[str, Any], limit: int = 45) -> str:
    rows: list[str] = []
    for item in (result.get("per_question") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        answer = item.get("user_answer")
        if not question or answer in (None, ""):
            continue
        rows.append(f"- {question[:160]} -> {str(answer)[:120]}")
    return "\n".join(rows)


def generate_short_description(module_name: str, result: dict[str, Any], report: dict[str, Any]) -> str:
    fallback = _short_description_lines(module_name, result, report)
    dimensions = [item for item in (report.get("dimensions") or []) if isinstance(item, dict)]
    dimension_text = "\n".join(
        f"- {item.get('label') or item.get('domain')}: {round(float(item.get('score') or 0), 1)}/100 ({'strong' if float(item.get('score') or 0) >= 70 else ('quiet' if float(item.get('score') or 0) < 45 else 'balanced')})"
        for item in dimensions
    )
    insights_text = "\n".join(
        f"- {item.get('title') or item.get('label')}: {item.get('insight') or item.get('interpretation') or ''}"
        for item in (report.get("insights") or [])
        if isinstance(item, dict)
    )
    answers_text = _raw_answer_digest(result)
    code = report.get("module") or ""
    prompt = "\n".join(
        [
            "You write short, public-safe profile summaries for Traitence assessment reports.",
            "Use the full report below: overall scores, dimension scores, insight summaries and the raw answers.",
            "Hard rules:",
            "- Write exactly five short lines, each a complete sentence under 20 words.",
            "- Be specific to this person's score pattern and answer themes, not generic filler.",
            "- Describe dimensions marked strong as strengths and dimensions marked quiet as growing edges; never call a quiet dimension a strength.",
            "- Reflect the mix: when there is at least one strong and one quiet dimension, name both.",
            "- This is published on a public profile, so keep it respectful and non-sensitive; do not quote raw answers verbatim.",
            "- Do not diagnose, do not claim clinical conditions, do not claim IQ/percentiles/rankings, do not assign a fixed personality type.",
            "- Do not use markdown bullets or numbering.",
            'Return ONLY JSON with a list of exactly five strings: {"lines": ["line 1", "line 2", "line 3", "line 4", "line 5"]}',
            "",
            f"Assessment: {module_name} ({code})",
            f"Overall score: {round(float(((result.get('overall') or {}).get('score') or 0)), 1)}/100",
            "",
            "Dimension scores (strong >= 70, quiet < 45, balanced in between):",
            dimension_text or "- none",
            "",
            "Report summary:",
            str(report.get("summary") or "")[:1200],
            "",
            "Key insights:",
            insights_text[:1200] or "- none",
            "",
            "Raw answers (question -> selected option):",
            answers_text or "- none",
        ]
    )
    parsed = _generate_short_with_ollama(prompt)
    data = parsed or {}
    lines = data.get("lines")
    if isinstance(lines, list):
        text = "\n".join(str(item) for item in lines if str(item or "").strip())
    else:
        text = str(data.get("short_description") or "")
    return _normalize_short_description(text, fallback)


def generate_module_report(
    module_code: str,
    module_name: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    response_times: dict[str, Any] | None,
    result: dict[str, Any],
) -> dict[str, Any]:
    module_def = load_module_definition(module_code)
    if not module_def:
        module_def = {"module": module_code, "name": module_name, "parameters": [], "insights": []}

    timing = summarize_timing(questions, response_times)
    grounding = build_response_grounding(questions, answers, result)
    base = _template_report(module_def, result, timing, grounding)
    prompt = _build_prompt(
        module_def, module_code, result, timing, base["dimensions"], base["insights"], grounding
    )

    parsed, model = _generate_with_ollama(prompt)
    if parsed:
        report = _merge_ai_report(base, parsed)
        report["model"] = model
    else:
        report = base
        report["model"] = "template-fallback"

    report["timing"] = timing
    report["response_grounding"] = grounding
    report["module"] = module_def.get("module") or module_code
    report["module_name"] = module_def.get("name") or module_name
    report["parameters"] = module_def.get("parameters") or []
    report["insights_definition"] = module_def.get("insights") or []
    return report
