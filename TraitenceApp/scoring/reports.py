from __future__ import annotations

import json
import re
import zlib
from pathlib import Path
from typing import Any

import requests
from django.conf import settings

from ..llm import chat_completion_json, parse_json_object
from .trait_meta import NEGATIVE, NEUTRAL, is_bipolar, orientation_for


def _model_name() -> str:
    return str(getattr(settings, "OPENAI_MODEL", "gpt-6-luna") or "gpt-6-luna")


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
        f"You spent about {total:g} seconds in all, averaging {average:g} seconds across "
        f"{answered} timed questions. That's a soft hint about your pace in the moment "
        "\u2014 nothing about your ability, and neither quicker nor slower is better."
    )


def _friend_note_fallback(module_name: str, report: dict[str, Any]) -> str:
    name = str(module_name or "this assessment").strip() or "this assessment"
    dimensions = [item for item in (report.get("dimensions") or []) if isinstance(item, dict)]
    dimensions.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    lead = str(dimensions[0].get("label") or dimensions[0].get("domain") or "").strip().lower() if dimensions else ""
    quiet = str(dimensions[-1].get("label") or dimensions[-1].get("domain") or "").strip().lower() if dimensions else ""
    if lead and quiet and lead != quiet:
        lead_text = lead[:1].upper() + lead[1:]
        return (
            f"Okay, real talk: you brought actual main-character energy to {name}. "
            f"{lead_text} was glowing, and even the low-key bits, like {quiet}, had their own little groove. "
            "Nothing here says you're bad at anything — it just says you're a whole person with a very you way of showing up. "
            "I'm genuinely rooting for you. Keep that spark and go be great."
        )
    return (
        f"Okay, real talk: you showed up for {name} and made it your own. That alone is a vibe I respect. "
        "You answered honestly, kept your cool, and didn't try to perform for the page — and that's the kind "
        "of energy I'd keep. You've got this, genuinely."
    )


def _clean_friend_note(note: Any, fallback: str) -> str:
    if not isinstance(note, str):
        return fallback
    text = note.strip()
    if not text or len(text) > 1200 or re.search(r"\d", text):
        return fallback
    return text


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
            f"Honestly, the thing that stood out on {name} was {top['label'].lower()} "
            f"({top['score']}/100) \u2014 that's where you had the most room to shine in this attempt. "
            f"{bottom['label'][:1].upper()}{bottom['label'][1:].lower()} ({bottom['score']}/100) was "
            f"quieter, and that's not a flaw; it just had less airtime this time. Your overall came "
            "out at "
            f"{overall}/100. I'd hold onto this as a snapshot of how you responded, not a label or a ranking."
        )
    else:
        summary = (
            f"Your overall on {name} came out at {overall}/100. "
            "It's a friendly snapshot of this attempt, not a label or a ranking."
        )

    return {
        "summary": summary,
        "friend_note": _friend_note_fallback(name, {"dimensions": dimensions}),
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
        "You are the reader's thoughtful, encouraging best friend and a sharp report writer for Traitence.",
        "Voice everywhere: warm, naturally upbeat, positive and genuinely on their side. Sound like a real friend who notices their strengths, offers practical perspective, and believes in them. Use contractions and everyday words; avoid forced slang, empty hype, judgment, or clinical language. Keep every encouraging claim grounded in the data.",
        f'Write a personalised, research-informed interpretation for the "{name}" ({module_code}) assessment. This is NOT IQ.',
        "Hard rules:",
        '- Address the reader as "you". Be specific, supportive, non-judgemental, and avoid vague filler.',
        "- Do NOT diagnose, do NOT claim clinical conditions, do NOT claim IQ/percentiles/rankings, do NOT invent unsupported composite scores.",
        "- Base every claim only on the supplied scores, bands, module definitions, and response-grounding notes. Do not infer personality from response times.",
        "- Timing may only appear in timing_note as a soft pacing note (deliberate/rushed feel) if useful; never imply speed = ability.",
        "- Do NOT repeat the same sentence structure across dimensions. Vary wording. Be concrete to THIS module and THESE responses.",
        "- Do NOT output internal instructions or meta text.",
        '- friend_note is a separate field: write 3 short paragraphs like a warm, encouraging best friend. Use "you". Be positive and genuine without forced slang or overpromising. Never include digits, scores, percentages, seconds, /100, strongest/quietest recaps, or report-style language. Do not repeat the structure of the report.',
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
        '"friend_note": "3 short paragraphs, warm encouraging best-friend voice, no numbers", '
        '"timing_note": "1-2 grounded sentences if timing data exists, otherwise empty string", '
        '"dimensions": [{"domain": "...", "meaning": "1-2 sentences: what this dimension means in this module", '
        '"behavioral_tendencies": "2-3 sentences: response-grounded tendencies you see from the answers/patterns", '
        '"potential_blind_spots": "1-2 sentences: plausible blind spots or trade-offs for this score/band", '
        '"professional_personal_implications": "1-2 sentences: relevant work/study/life implications (non-clinical)", '
        '"development_exercises": "2-3 concrete, actionable steps tailored to this dimension, orientation and band (numbered or semicolon-separated in text)"}], '
        '"insights": [{"key": "...", "title": "short title", "insight": "2-4 sentences: meaningful cross-dimensional pattern grounded in these scores", '
        '"action": "1-2 concrete next steps"}]}',
        "",
        f"Only use these numerical values from the assessment data: overall {overall}/100 and the per-dimension scores listed below. The friend_note field is the sole exception: it must contain no numbers of any kind.",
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
        "Output JSON only. Include a non-empty summary and friend_note, a timing_note string, every listed dimension, and every listed insight. "
        "For each dimension include all five fields; for each insight include title, insight and action. Never leave narrative fields to be filled by a template. "
        "development_exercises must be practical and specific to the trait, orientation and band, not generic platitudes. "
        "Write a fresh summary and fresh insight prose that is specific to this module; do not reuse boilerplate."
    )
    return "\n".join(lines)


def _parse_json_object(text: str) -> dict[str, Any] | None:
    return parse_json_object(text)


def _merge_ai_report(base: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    report = dict(base)
    def required_text(value: Any, field: str, *, allow_empty: bool = False) -> str:
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            raise ValueError(f"AI report is missing required text for {field}.")
        return value.strip()

    report["summary"] = required_text(parsed.get("summary"), "summary")
    timing_note = required_text(parsed.get("timing_note"), "timing_note", allow_empty=True)
    if report.get("timing", {}).get("answered_questions") and not timing_note:
        raise ValueError("AI report is missing a timing note for available timing data.")
    report["timing_note"] = timing_note

    friend_note = _clean_friend_note(parsed.get("friend_note"), "")
    if not friend_note:
        raise ValueError("AI report is missing a valid friend note.")
    report["friend_note"] = friend_note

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
        if not override:
            raise ValueError(f"AI report is missing dimension {dim.get('domain')}.")
        for field in text_fields[:5]:
            item[field] = required_text(override.get(field), f"{dim.get('domain')}.{field}")
        item["interpretation"] = item["behavioral_tendencies"]
        item["action"] = item["development_exercises"]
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
        if not override:
            raise ValueError(f"AI report is missing insight {insight.get('key')}.")
        item["title"] = required_text(override.get("title"), f"{insight.get('key')}.title")
        item["insight"] = required_text(
            override.get("insight") or override.get("interpretation"),
            f"{insight.get('key')}.insight",
        )
        item["interpretation"] = item["insight"]
        item["action"] = required_text(override.get("action"), f"{insight.get('key')}.action")
        merged_insights.append(item)
    report["insights"] = merged_insights

    return report


def _generate_with_ollama(prompt: str, *, max_tokens: int = 3500) -> tuple[dict[str, Any] | None, str]:
    model = _model_name()
    try:
        parsed = chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=120,
            max_tokens=max_tokens,
            reasoning_effort="low",
        )
    except requests.HTTPError:
        raise
    except Exception:
        parsed = None
    if parsed:
        return parsed, model
    return None, ""


def _generate_short_with_ollama(prompt: str) -> dict[str, Any] | None:
    try:
        return chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=60,
            max_tokens=300,
            reasoning_effort="low",
        )
    except requests.HTTPError:
        raise
    except Exception:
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


def _raw_answer_digest(result: dict[str, Any], limit: int = 12) -> str:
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
    )[:900]
    answers_text = _raw_answer_digest(result)
    code = report.get("module") or ""
    prompt = "\n".join(
        [
            "You write short, public-safe profile summaries for Traitence assessment reports.",
            "Sound like the reader's confident, funky best friend: upbeat, normal, positive, and genuinely on their side, while staying exact and respectful.",
            "Use the report below: overall, dimension scores, and key insights. Keep it specific to this score pattern.",
            "Hard rules:",
            "- Write exactly five short lines, each a complete sentence under 20 words.",
            "- Describe dimensions marked strong as strengths and dimensions marked quiet as growing edges; never call a quiet dimension a strength.",
            "- Reflect the mix: when there is at least one strong and one quiet dimension, name both.",
            "- Public-safe and respectful; do not quote raw answers verbatim.",
            "- Do not diagnose, do not claim clinical conditions, do not claim IQ/percentiles/rankings, do not assign a fixed personality type.",
            "- Do not use markdown bullets or numbering.",
            'Return ONLY JSON with a list of exactly five strings: {"lines": ["line 1", "line 2", "line 3", "line 4", "line 5"]}',
            "",
            f"Assessment: {module_name} ({code})",
            f"Overall score: {round(float(((result.get('overall') or {}).get('score') or 0)), 1)}/100",
            "Dimension scores (strong >= 70, quiet < 45, balanced in between):",
            dimension_text or "- none",
            "Report summary:",
            str(report.get("summary") or "")[:700],
            "Key insights:",
            insights_text or "- none",
            "Answer themes (do not quote):",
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


def _iq_dimensions(result: dict[str, Any]) -> list[dict[str, Any]]:
    dimensions: list[dict[str, Any]] = []
    for domain, data in (result.get("domains") or {}).items():
        try:
            score = float((data or {}).get("score") or 0)
        except (TypeError, ValueError):
            score = 0.0
        dimensions.append(
            {
                "domain": domain,
                "label": (data or {}).get("label") or str(domain).replace("_", " ").title(),
                "score": round(score, 1),
                "band": _band(score),
            }
        )
    dimensions.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    return dimensions


def _iq_base_summary(module_name: str, result: dict[str, Any], dimensions: list[dict[str, Any]]) -> str:
    overall_data = result.get("overall") or {}
    try:
        weighted = float(overall_data.get("weighted_cognitive_score") or 0)
    except (TypeError, ValueError):
        weighted = 0.0
    total = int(_num(overall_data.get("total_questions")))
    answered = int(_num(overall_data.get("answered")))
    correct = int(_num(overall_data.get("correct")))
    unanswered = int(_num(overall_data.get("unanswered"), max(0, total - answered)))
    answered_but_not_correct = max(0, answered - correct)
    strongest = dimensions[0]["label"] if dimensions else "your reasoning areas"
    growth = dimensions[-1]["label"] if len(dimensions) > 1 else strongest
    return (
        f"You scored {weighted:.1f}/100 on this attempt. You answered {answered} of {total} questions — "
        f"{correct} you got right, {answered_but_not_correct} were good tries to learn from, and {unanswered} were skipped. "
        f"{strongest} came through as a nice strength this time, and {growth} is a great area to keep practicing. "
        "This is just a friendly snapshot of this attempt, not a fixed label or a clinical score."
    )


def _iq_base_insights(result: dict[str, Any], dimensions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    insights: list[dict[str, Any]] = []
    domains = result.get("domains") or {}
    if dimensions:
        strongest = dimensions[0]
        stats = domains.get(strongest.get("domain")) or {}
        insights.append(
            {
                "key": "strongest_area",
                "label": "Where you shined",
                "title": "Where you shined",
                "domains": [strongest.get("domain")],
                    "insight": (
                        f"{strongest.get('label')} was a real bright spot in this attempt "
                        f"({float(strongest.get('score') or 0):.1f}/100), with "
                        f"{int(_num(stats.get('correct')))} of {int(_num(stats.get('total_questions')))} questions you got right. "
                        "It is a lovely strength to build on in this set."
                    ),
                    "action": (
                        f"Look back at the {str(strongest.get('label') or '').lower()} questions you got right and write down "
                        "what worked, so you can try the same approach again."
                    ),
            }
        )
        if len(dimensions) > 1:
            growth = dimensions[-1]
            stats = domains.get(growth.get("domain")) or {}
            insights.append(
                {
                    "key": "growth_area",
                    "label": "Room to grow",
                    "title": "Room to grow",
                    "domains": [growth.get("domain")],
                    "insight": (
                        f"{growth.get('label')} is a nice area to keep practicing "
                        f"({float(growth.get('score') or 0):.1f}/100), with "
                        f"{int(_num(stats.get('correct')))} of {int(_num(stats.get('total_questions')))} questions you got right. "
                        "The friendly walkthroughs can help you spot one small step to try next."
                    ),
                    "action": (
                        f"Try two or three {str(growth.get('label') or '').lower()} questions with the walkthrough, then "
                        "attempt a similar one on your own and notice how it feels."
                    ),
                }
            )
    consistency = result.get("consistency") or {}
    if consistency.get("score") is not None:
        insights.append(
            {
                "key": "consistency",
                "label": "How balanced your profile is",
                "title": "How balanced your profile is",
                "domains": [],
                "insight": (
                    f"The evenness indicator is {float(consistency.get('score') or 0):.1f}/100. "
                    f"{consistency.get('label') or 'This describes how similar the four domain accuracy percentages were.'} "
                    f"Calculation: {consistency.get('formula') or '100 minus twice the standard deviation of domain accuracy percentages.'}"
                ),
                    "action": "When you try again later, compare the same areas to see how your pattern grows.",
            }
        )
    memory = result.get("memory") or {}
    if memory.get("sequential_memory_score") is not None:
        exercises = memory.get("exercises") or []
        exact = sum(1 for item in exercises if isinstance(item, dict) and item.get("exact_match"))
        insights.append(
            {
                "key": "recall",
                "label": "Memory recall snapshot",
                "title": "Memory recall snapshot",
                "domains": ["memory_recall"],
                "insight": (
                    f"Across {len(exercises)} short recall tasks, {exact} matched the target exactly. "
                    f"The combined recall indicator is {float(memory.get('sequential_memory_score') or 0):.1f}/100, "
                    f"based on {memory.get('sequential_memory_formula') or '0.6 × positional accuracy + 0.4 × character retention'}. "
                    "It is just a snapshot of these three sequences."
                ),
                "action": "Compare each sequence with the target position by position, then try it again after a short break using chunking.",
            }
        )
    difficulty = ((result.get("accuracy") or {}).get("difficulty_wise_accuracy") or {})
    if difficulty:
        rows = [
            f"{level} {int(_num((difficulty.get(level) or {}).get('correct')))}/{int(_num((difficulty.get(level) or {}).get('total')))}"
            for level in ("easy", "moderate", "hard")
            if int(_num((difficulty.get(level) or {}).get("total")))
        ]
        if rows:
            insights.append(
                {
                    "key": "difficulty",
                    "title": "How difficulty felt",
                    "title": "How difficulty felt",
                    "domains": [],
                    "insight": (
                        "How you did by difficulty: " + ", ".join(rows) + ". "
                        "This shows how many you got right at each level (skipped ones just don't add points)."
                    ),
                    "action": "Try the friendly walkthroughs for the level you found trickiest, then have a go at a similar question on your own.",
                }
            )
    return insights


def _iq_question_digest(result: dict[str, Any], limit: int = 50) -> str:
    rows: list[str] = []
    for item in (result.get("per_question") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        rows.append(
            "- "
            f"Q{item.get('number')} "
            f"[{item.get('domain') or 'general'}/{item.get('difficulty') or 'moderate'}] "
            f"outcome={'got it right' if item.get('correct') else 'a good try or skipped'} | "
            f"question: {str(item.get('question') or '')[:160]} | "
            f"what you entered: {str(item.get('user_answer')) if item.get('answered') else 'skipped'} | "
            f"best answer: {str(item.get('correct_answer') or '')[:120]}"
        )
    return "\n".join(rows)


def _build_iq_prompt(
    module_name: str,
    result: dict[str, Any],
    dimensions: list[dict[str, Any]],
    insights: list[dict[str, Any]],
    timing: dict[str, Any],
) -> str:
    overall = round(float((result.get("overall") or {}).get("weighted_cognitive_score") or 0), 1)
    data = {
        "overall": result.get("overall") or {},
        "accuracy": result.get("accuracy") or {},
        "problem_solving": result.get("problem_solving") or {},
        "consistency": result.get("consistency") or {},
        "cognitive_efficiency": result.get("cognitive_efficiency") or {},
        "memory": {
            key: value
            for key, value in (result.get("memory") or {}).items()
            if key != "exercises"
        },
        "memory_tasks": [
            {
                "question": item.get("question"),
                "source_question": item.get("source_question"),
                "character_retention_percent": item.get("character_retention_percent"),
                "positional_accuracy_percent": item.get("positional_accuracy_percent"),
                "ordered_characters_retained": item.get("ordered_characters_retained"),
                "correct_positions": item.get("correct_positions"),
                "exact_match": item.get("exact_match"),
            }
            for item in ((result.get("memory") or {}).get("exercises") or [])
            if isinstance(item, dict)
        ],
    }
    compact_data = {k: v for k, v in data.items() if k not in ("memory", "memory_tasks")}
    compact_data["memory"] = data.get("memory") or {}
    compact_data["memory_tasks"] = data.get("memory_tasks") or []
    return "\n".join(
        [
            "You are the reader's confident, funky best friend and a narrative writer for Traitence. You write explanations and guidance only.",
            f'Write a personalised, user-friendly interpretation for the "{module_name}" assessment.',
            "Tone: upbeat, casual, positive, assured, kind, clear, human. Never rude/harsh/judgmental/clinical. Celebrate what went well; frame gaps as room to grow/things to try next (never failures/weaknesses). Avoid wrong/incorrect/poor/weak/failed/deficiency; prefer got right, a good try, not quite this time, skipped. Plain language.",
            "Hard rules: Keep all supplied numbers/counts unchanged; never invent/rescale scores. No IQ-style scores, standardized IQ, percentiles, population rankings, diagnoses, superiority, giftedness or fixed ability labels. Friendly snapshot of this attempt only. Base every claim only on supplied counts/scores/per-question outcomes/calculation notes/difficulty/memory data. Use counts exactly but phrase kindly. Explain each reasoning domain (what it measures, what went nicely, one friendly practical tip). Mention gently that skipped questions don't add points. Memory is only 3 short recall tasks (character retention + positional accuracy) - no broad memory claims. Timing is light context only; never imply speed equals ability. Recommendations concrete and easy to try. Keep caveats short/friendly. Address reader as \"you\". Do not quote raw answers verbatim. Do not repeat sentence structure across dimensions.",
            'friend_note: 3 short paragraphs like a funky, confident best friend hyping the reader up with real evidence. Upbeat/normal/positive, never sappy/stiff. No digits/scores/percentages/seconds//100/strongest-quietest recap. Do not repeat report structure.',
            "Return ONLY JSON matching schema. No markdown/fences.",
            "Schema (exact keys):",
            '{"summary":"4-6 sentences","friend_note":"3 short paragraphs, no numbers","timing_note":"1-2 sentences or empty string","dimensions":[{"domain":"...","meaning":"1-2 sentences","behavioral_tendencies":"2-3 sentences","potential_blind_spots":"1-2 sentences","professional_personal_implications":"1-2 sentences","development_exercises":"2-3 concrete steps"}],"insights":[{"key":"...","title":"short title","insight":"2-4 sentences","action":"1-2 concrete next steps"}],"interpretation":{"report_title":"Your Cognitive Performance Profile","executive_summary":"2-4 sentences","overall_interpretation":"3-5 sentences","domain_analysis":{"logical_reasoning":{"interpretation":"2-3 sentences","relative_position":"1 sentence","observed_strengths":["..."],"development_opportunities":["..."]},"numerical_reasoning":{"interpretation":"2-3 sentences","relative_position":"1 sentence","observed_strengths":["..."],"development_opportunities":["..."]},"verbal_reasoning":{"interpretation":"2-3 sentences","relative_position":"1 sentence","observed_strengths":["..."],"development_opportunities":["..."]},"abstract_reasoning":{"interpretation":"2-3 sentences","relative_position":"1 sentence","observed_strengths":["..."],"development_opportunities":["..."]},"memory_recall":{"interpretation":"2-3 sentences","relative_position":"1 sentence","limitations":["..."]}},"cognitive_strengths":["..."],"development_areas":["..."],"difficulty_analysis":"2-4 sentences","memory_analysis":"2-4 sentences","response_time_analysis":"1-3 sentences or empty string","personalised_recommendations":["..."],"interpretation_limitations":["..."],"closing_note":"1-2 sentences"}}',
            f"Overall weighted cognitive score (from data): {overall}/100 (friend_note must contain no numbers).",
            "Computed data:",
            json.dumps(compact_data, ensure_ascii=False),
            "Timing (soft context only):",
            json.dumps(timing, ensure_ascii=False),
            "Dimensions (keep domain/score unchanged):",
            json.dumps(dimensions, ensure_ascii=False),
            "Insight keys to write (keep keys unchanged):",
            json.dumps([{"key": item.get("key"), "label": item.get("label"), "domains": item.get("domains") or []} for item in insights if isinstance(item, dict) and item.get("key")], ensure_ascii=False),
            "Per-question outcomes (got right / good try / skipped = source of truth):",
            _iq_question_digest(result, limit=35) or "- none",
            "Return JSON only.",
        ]
    )


IQ_INTERPRETATION_DOMAINS = (
    "logical_reasoning",
    "numerical_reasoning",
    "verbal_reasoning",
    "abstract_reasoning",
    "memory_recall",
)

IQ_INTERPRETATION_SCHEMA = {
    "report_title": "Your Cognitive Performance Profile",
    "executive_summary": "",
    "overall_interpretation": "",
    "domain_analysis": {
        "logical_reasoning": {
            "interpretation": "",
            "relative_position": "",
            "observed_strengths": [],
            "development_opportunities": [],
        },
        "numerical_reasoning": {
            "interpretation": "",
            "relative_position": "",
            "observed_strengths": [],
            "development_opportunities": [],
        },
        "verbal_reasoning": {
            "interpretation": "",
            "relative_position": "",
            "observed_strengths": [],
            "development_opportunities": [],
        },
        "abstract_reasoning": {
            "interpretation": "",
            "relative_position": "",
            "observed_strengths": [],
            "development_opportunities": [],
        },
        "memory_recall": {
            "interpretation": "",
            "relative_position": "",
            "limitations": [],
        },
    },
    "cognitive_strengths": [],
    "development_areas": [],
    "difficulty_analysis": "",
    "memory_analysis": "",
    "response_time_analysis": "",
    "personalised_recommendations": [],
    "interpretation_limitations": [],
    "closing_note": "",
}

IQ_DOMAIN_PRACTICE = {
    "logical_reasoning": (
        "write the stated rule in your own words, eliminate options that break any one condition, then use a worked example to self-explain why the remaining option follows"
    ),
    "numerical_reasoning": (
        "estimate the answer before calculating, write each operation and unit, then check the result with an inverse operation or a rough proportion"
    ),
    "verbal_reasoning": (
        "underline the premise, paraphrase the question, and reject options that need an extra assumption not present in the wording"
    ),
    "abstract_reasoning": (
        "name the rule in one sentence, test it against every item in the sequence, then solve a similar item and explain the transformation step by step"
    ),
    "memory_recall": (
        "chunk the target into small groups, review it after a short delay, and compare each recall attempt position by position with the original sequence"
    ),
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _texts(value: Any) -> list[str]:
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    text = _text(value)
    return [text] if text else []


def _iq_domain_label(domains: dict[str, Any], key: str) -> str:
    data = domains.get(key) or {}
    return _text(data.get("label")) or key.replace("_", " ").title()


def _iq_evidence_sentence(domains: dict[str, Any], key: str) -> str:
    data = domains.get(key) or {}
    label = _iq_domain_label(domains, key)
    return (
        f"{label}: {_num(data.get('score')):.1f}/100, "
        f"{int(_num(data.get('correct')))} of {int(_num(data.get('total_questions')))} items correct, "
        f"{int(_num(data.get('answered')))} answered."
    )


def build_iq_interpretation(
    module_name: str,
    result: dict[str, Any],
    timing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = result or {}
    timing = timing or (result.get("timing") or {})
    overall = result.get("overall") or {}
    domains = result.get("domains") or {}
    memory = result.get("memory") or {}
    accuracy = result.get("accuracy") or {}

    total = int(_num(overall.get("total_questions")))
    answered = int(_num(overall.get("answered")))
    correct = int(_num(overall.get("correct")))
    unanswered = int(_num(overall.get("unanswered"), max(0, total - answered)))
    answered_but_not_correct = max(0, answered - correct)
    weighted = _num(overall.get("weighted_cognitive_score"))
    cognitive_total = int(_num(overall.get("cognitive_questions")))
    cognitive_correct = int(_num(overall.get("cognitive_correct")))

    reasoning_domains = IQ_INTERPRETATION_DOMAINS[:-1]
    scores = {key: _num((domains.get(key) or {}).get("score")) for key in reasoning_domains}
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_score = ranked[0][1] if ranked else 0.0
    bottom_score = ranked[-1][1] if ranked else 0.0
    spread = top_score - bottom_score
    top_keys = [key for key, score in ranked if top_score - score <= 5] if ranked else []
    bottom_keys = [key for key, score in ranked if score - bottom_score <= 5] if ranked else []

    def relative_position(key: str) -> str:
        score = scores.get(key, 0.0)
        if spread <= 5:
            return "Closely matched the other reasoning domains in this attempt."
        if top_score - score <= 5:
            return "Among the relatively higher-scoring domains in this attempt."
        if score - bottom_score <= 5:
            return "A nice area to keep growing in this attempt."
        return "Mid-range within this attempt."

    domain_meanings = {
        "logical_reasoning": (
            "Logical reasoning measures how well you apply stated conditions, track necessary and sufficient rules, "
            "and draw only the conclusion that follows."
        ),
        "numerical_reasoning": (
            "Numerical reasoning measures calculation, proportions, rates and the ability to choose an operation that "
            "fits the quantities in the problem."
        ),
        "verbal_reasoning": (
            "Verbal reasoning measures how precisely you interpret wording, identify premises and distinguish equivalent "
            "meanings from plausible but unsupported statements."
        ),
        "abstract_reasoning": (
            "Abstract reasoning measures how you detect sequences, transformations and underlying rules when the "
            "material is unfamiliar."
        ),
    }

    domain_analysis: dict[str, Any] = {}
    for key in IQ_INTERPRETATION_DOMAINS:
        if key == "memory_recall":
            exercises = memory.get("exercises") or []
            task_bits = []
            for index, item in enumerate(exercises, start=1):
                if not isinstance(item, dict):
                    continue
                source = item.get("source_question")
                source_text = f"shown before Q{source}" if source else "recall task"
                task_bits.append(
                    f"Recall {index} ({source_text}): {_num(item.get('character_retention_percent')):.1f}% character retention, "
                    f"{_num(item.get('positional_accuracy_percent')):.1f}% positional accuracy, "
                    f"{'exact match' if item.get('exact_match') else 'not an exact match'}."
                )
            memory_interpretation = (
                "Recall was scored by comparing each submitted sequence with the item shown earlier. Character retention "
                "counts the longest ordered run of target characters preserved, divided by the six characters shown. "
                "Positional accuracy counts characters entered in their original position, divided by six. "
            )
            if task_bits:
                memory_interpretation += " ".join(task_bits)
            domain_analysis[key] = {
                "interpretation": memory_interpretation,
                "relative_position": "Reported separately from the four reasoning domains; not ranked against them.",
                "limitations": [
                    "Only three short recall tasks were included, so this is not a broad memory index.",
                    "Character retention preserves order but allows insertions; positional accuracy requires the original slot.",
                    f"The combined recall indicator uses {memory.get('sequential_memory_formula') or '0.6 × positional accuracy + 0.4 × character retention'}.",
                ],
            }
            continue

        data = domains.get(key) or {}
        domain_total = int(_num(data.get("total_questions")))
        domain_answered = int(_num(data.get("answered")))
        domain_correct = int(_num(data.get("correct")))
        domain_unanswered = max(0, domain_total - domain_answered)
        domain_not_correct = max(0, domain_answered - domain_correct)
        observed = [
            f"Weighted domain score: {_num(data.get('score')):.1f}/100 from "
            f"{_num(data.get('earned_weight')):.1f} of {_num(data.get('total_weight')):.1f} weighted points.",
            f"In this area: {domain_correct} got right, {domain_not_correct} to learn from, and {domain_unanswered} skipped (out of {domain_total}).",
            f"How you did here: {_num(data.get('accuracy_percent')):.1f}% of the questions in this area you got right.",
        ]
        opportunities = []
        if domain_unanswered:
            opportunities.append(
                f"You skipped {domain_unanswered} question(s) here — next time, try a quick first answer and come back to the tricky ones."
            )
        if domain_not_correct:
            opportunities.append(
                f"{domain_not_correct} answer(s) didn't match the best answer this time — the step-by-step walkthrough can help you spot one idea to try next."
            )
        opportunities.append(IQ_DOMAIN_PRACTICE[key])
        if domain_total < 5:
            opportunities.append(f"This domain had only {domain_total} item(s), so the relative position is provisional.")

        domain_analysis[key] = {
            "interpretation": (
                f"{domain_meanings[key]} On this attempt, you got {domain_correct} of {domain_total} questions right, "
                f"{domain_not_correct} were good tries to learn from and {domain_unanswered} were skipped."
            ),
            "relative_position": relative_position(key),
            "observed_strengths": observed,
            "development_opportunities": opportunities,
        }

    if not ranked:
        strengths = [
            "There isn't enough domain data from this attempt to highlight a strength yet."
        ]
        development_areas = [
            "There isn't enough domain data from this attempt to suggest one area to focus on yet."
        ]
    elif spread <= 5:
        strengths = [
            "Your domain scores were nicely matched this time, so there isn't one standout area to highlight."
        ]
        development_areas = [
            "Your domain scores were close, so there isn't one clear area to focus on — the practice steps are simply ideas to try."
        ]
    else:
        strengths = [
            f"{_iq_domain_label(domains, key)}: {scores[key]:.1f}/100 "
            f"({int(_num((domains.get(key) or {}).get('correct')))}/{int(_num((domains.get(key) or {}).get('total_questions')))} you got right)."
            for key in top_keys
        ]
        development_areas = [
            f"{_iq_domain_label(domains, key)}: {scores[key]:.1f}/100 "
            f"({int(_num((domains.get(key) or {}).get('correct')))}/{int(_num((domains.get(key) or {}).get('total_questions')))} correct); "
            f"based on {int(_num((domains.get(key) or {}).get('total_questions')))} item(s)."
            for key in bottom_keys
        ]

    difficulty = accuracy.get("difficulty_wise_accuracy") or {}
    difficulty_rows = []
    for level in ("easy", "moderate", "hard"):
        item = difficulty.get(level) or {}
        difficulty_rows.append(
            f"{level.title()}: {int(_num(item.get('correct')))}/{int(_num(item.get('total')))} you got right "
            f"({_num(item.get('accuracy_percent')):.1f}%), from {int(_num(item.get('answered')))} answered and "
            f"{int(_num(item.get('unanswered')))} skipped"
        )
    easy_pct = _num((difficulty.get("easy") or {}).get("accuracy_percent"))
    hard_pct = _num((difficulty.get("hard") or {}).get("accuracy_percent"))
    trend = "held fairly steady"
    if easy_pct - hard_pct > 5:
        trend = "felt trickier on harder items"
    elif hard_pct - easy_pct > 5:
        trend = "went nicely on harder items"
    small_difficulty = any(int(_num((difficulty.get(level) or {}).get("total"))) < 5 for level in ("easy", "moderate", "hard"))
    no_difficulty_data = all(int(_num((difficulty.get(level) or {}).get("total"))) == 0 for level in ("easy", "moderate", "hard"))
    difficulty_analysis = (
            "There isn't enough difficulty-level data to compare easy, moderate and hard questions yet."
        if no_difficulty_data
        else (
            "For each level, this looks at how many you got right out of all the questions (skipped ones just do not add points). "
            + ", ".join(difficulty_rows)
            + ". Accuracy " + trend + " as item complexity increased. "
            + ("Some difficulty levels contained very few items, so that comparison is provisional. " if small_difficulty else "")
            + "If the harder ones felt tricky, that is completely normal — tougher questions and skipped ones can both play a part."
        )
    )

    exercises = memory.get("exercises") or []
    if exercises:
        task_bits = []
        for index, item in enumerate(exercises, start=1):
            if not isinstance(item, dict):
                continue
            source = item.get("source_question")
            source_text = f"shown before Q{source}" if source else "recall task"
            task_bits.append(
                f"Recall {index} ({source_text}) retained {_num(item.get('ordered_characters_retained'))}/"
                f"{int(_num(item.get('target_length')))} characters in order and placed "
                f"{_num(item.get('correct_positions'))}/{int(_num(item.get('target_length')))} in the correct position "
                f"({_num(item.get('character_retention_percent')):.1f}% retention, "
                f"{_num(item.get('positional_accuracy_percent')):.1f}% positional accuracy)."
            )
        memory_analysis = (
            "Across the three short recall tasks, character retention is the longest ordered run of target characters "
            "preserved divided by the six characters shown, while positional accuracy is the number of characters in "
            "their original slot divided by six. "
            + " ".join(task_bits)
            + f" The combined indicator averages {memory.get('sequential_memory_formula') or '0.6 × positional accuracy + 0.4 × character retention'}, "
            + f"giving {_num(memory.get('sequential_memory_score')):.1f}/100. These figures describe only these three tasks."
        )
    else:
        memory_analysis = (
            "Recall details weren't available this time. This assessment has just three recall tasks, so even full "
            "data would only describe those tasks. Character retention looks at characters kept in order; positional "
            "accuracy looks at characters kept in the same spot."
        )

    avg_time = timing.get("average_response_time_seconds", timing.get("average_seconds"))
    correct_time = timing.get("average_correct_response_time_seconds")
    cognitive_time = timing.get("average_cognitive_response_time_seconds")
    time_count = timing.get("questions_with_timing", timing.get("answered_questions"))
    if avg_time is not None:
        response_time_analysis = (
            f"Response times were recorded for {int(_num(time_count))} question(s). The average recorded time was "
            f"{_num(avg_time):.1f} seconds per question"
            + (f", with {_num(correct_time):.1f} seconds on correct cognitive answers" if correct_time is not None else "")
            + (f" and {_num(cognitive_time):.1f} seconds on cognitive items overall" if cognitive_time is not None else "")
            + ". This is just a pace snapshot for this attempt — going faster or slower does not mean better or worse."
        )
    else:
        response_time_analysis = (
            "No usable response-time data was recorded, so there's nothing to say about pace this time."
        )

    recommendations = []
    focus_keys = bottom_keys[:2] if spread > 5 else [key for key, _ in ranked[:2]]
    for key in focus_keys:
        label = _iq_domain_label(domains, key)
        recommendations.append(f"For {label.lower()}: {IQ_DOMAIN_PRACTICE[key].strip()}")
    if easy_pct - hard_pct > 5:
        recommendations.append(
            "Start with the harder questions you'd like to revisit: write the rule in one sentence, then try a similar question on your own."
        )
    if unanswered:
        recommendations.append(
            f"You skipped {unanswered} of {total} question(s) this time — try a quick first answer next time, then come back to the tricky ones."
        )
    if exercises and not all(bool(item.get("exact_match")) for item in exercises if isinstance(item, dict)):
        recommendations.append(
            "For the recall tasks, compare each attempt with the target position by position, then retry the same sequence after a short delay using chunking."
        )
    recommendations.append(
        "Compare a later attempt domain by domain, focusing on the same item types rather than treating one attempt as a fixed label."
    )

    difficulty_phrase = ", ".join(
        f"{level}: {_num((difficulty.get(level) or {}).get('accuracy_percent')):.1f}%"
        for level in ("easy", "moderate", "hard")
        if int(_num((difficulty.get(level) or {}).get("total")))
    )
    memory_phrase = (
        f"the three recall tasks averaged {_num(memory.get('memory_retention_percent')):.1f}% character retention and "
        f"{_num(memory.get('average_positional_accuracy_percent')):.1f}% positional accuracy"
        if memory.get("memory_retention_percent") is not None
        else "recall data was not available"
    )
    relative_phrase = (
        "Your reasoning areas were pretty closely matched this time, so there is no need to force a strongest-to-growth ranking."
        if spread <= 5
        else f"The areas that stood out most this time were {', '.join(_iq_domain_label(domains, key) for key in top_keys)}, and {', '.join(_iq_domain_label(domains, key) for key in bottom_keys)} are great areas to keep practicing."
    )

    return {
        "report_title": "Your Cognitive Performance Profile",
        "executive_summary": (
            f"On this assessment, your weighted cognitive score was {weighted:.1f}/100. You answered {answered} of "
            f"{total} questions: {correct} you got right, {answered_but_not_correct} to learn from, and {unanswered} skipped. "
            f"Across {cognitive_total} thinking questions, {cognitive_correct} were answered well. {relative_phrase} "
            + (f"Difficulty accuracy was {difficulty_phrase}. " if difficulty_phrase else "")
            + f"For recall, {memory_phrase}. "
            "Together, these results show what went well and where a little practice could help."
        ),
        "overall_interpretation": (
            f"Your score comes from the points you earned across the thinking and memory-recall questions ({weighted:.1f}/100). "
            f"Across all questions, you got {_num(accuracy.get('overall_accuracy_percent')):.1f}% right; on thinking questions alone, it was "
            f"{_num(accuracy.get('cognitive_accuracy_percent')):.1f}%. Skipped questions just don't add points. "
            "The domain, difficulty and recall views are simply different ways of looking at this same attempt — together they tell a fuller story than one number."
        ),
        "domain_analysis": domain_analysis,
        "cognitive_strengths": strengths,
        "development_areas": development_areas,
        "difficulty_analysis": difficulty_analysis,
        "memory_analysis": memory_analysis,
        "response_time_analysis": response_time_analysis,
        "personalised_recommendations": recommendations,
        "interpretation_limitations": [
            "This is a friendly snapshot from this set of questions — not a clinical test or a fixed measure of who you are.",
            "One attempt is just one moment; things like familiarity, tiredness, or guessing can all play a part.",
            "The memory part includes only three short recall tasks, so it is just a small glimpse.",
            "Timing and the other indicators are simple, descriptive numbers for this attempt, not deep psychological measures.",
        ],
        "closing_note": (
            "Use this as a friendly starting point: compare how you do across attempts rather than treating "
            "one result as a fixed label."
            if not ranked
            else (
                f"Use this as a friendly starting point: keep what worked in "
                f"{', '.join(_iq_domain_label(domains, key).lower() for key in top_keys)}, "
                "try the friendly tips for the areas to grow, and notice how things change across attempts "
                "rather than treating one result as a fixed label."
            )
        ),
    }


def _build_iq_interpretation_prompt(
    module_name: str,
    result: dict[str, Any],
    timing: dict[str, Any] | None,
) -> str:
    result = result or {}
    overall = result.get("overall") or {}
    total = int(_num(overall.get("total_questions")))
    answered = int(_num(overall.get("answered")))
    correct = int(_num(overall.get("correct")))
    evidence = []
    for item in (result.get("per_question") or [])[:50]:
        if not isinstance(item, dict):
            continue
        evidence.append(
            {
                "question": str(item.get("question") or "")[:160],
                "domain": item.get("domain"),
                "difficulty": item.get("difficulty"),
                "outcome": "got it right" if item.get("correct") else "a good try or skipped",
                "answered": bool(item.get("answered")),
                "response_time_seconds": item.get("response_time_seconds"),
            }
        )
    data = {
        "assessment_name": module_name,
        "assessment_version": result.get("engine"),
        "completion": {
            "total_questions": total,
            "attempted": answered,
            "correct": correct,
            "answered_but_not_correct": max(0, answered - correct),
            "unanswered": overall.get("unanswered"),
            "completion_percent": round(100.0 * answered / total, 2) if total else 0.0,
            "validity_note": "Scores are based on the answers you gave; skipped questions simply don't add points.",
        },
        "weighted_overall_performance": overall,
        "calculation_notes": {
            "weighted_score": (overall.get("score_basis") or ""),
            "accuracy": (result.get("accuracy") or {}).get("basis") or "",
            "cognitive_efficiency": (result.get("cognitive_efficiency") or {}).get("basis") or "",
            "memory": (result.get("memory") or {}).get("sequential_memory_formula") or "",
            "consistency": (result.get("consistency") or {}).get("basis") or "",
        },
        "domains": {
            key: {
                "label": (value or {}).get("label") or key.replace("_", " ").title(),
                "score": (value or {}).get("score"),
                "earned_points": (value or {}).get("earned_weight"),
                "maximum_points": (value or {}).get("total_weight"),
                "correct": (value or {}).get("correct"),
                "total_questions": (value or {}).get("total_questions"),
                "answered": (value or {}).get("answered"),
                "accuracy_percent": (value or {}).get("accuracy_percent"),
            }
            for key, value in (result.get("domains") or {}).items()
        },
        "performance_by_difficulty": (result.get("accuracy") or {}).get("difficulty_wise_accuracy") or {},
        "memory_recall": {
            key: value
            for key, value in (result.get("memory") or {}).items()
            if key != "exercises"
        },
        "memory_tasks": [
            {
                "question": item.get("question"),
                "source_question": item.get("source_question"),
                "target": item.get("target"),
                "response": item.get("response"),
                "target_length": item.get("target_length"),
                "ordered_characters_retained": item.get("ordered_characters_retained"),
                "correct_positions": item.get("correct_positions"),
                "character_retention_percent": item.get("character_retention_percent"),
                "positional_accuracy_percent": item.get("positional_accuracy_percent"),
                "exact_match": item.get("exact_match"),
            }
            for item in ((result.get("memory") or {}).get("exercises") or [])
            if isinstance(item, dict)
        ],
        "response_time_statistics": timing or (result.get("timing") or {}),
        "scoring_timing": result.get("timing") or {},
        "other_descriptive_indicators": {
            "cognitive_efficiency": result.get("cognitive_efficiency") or {},
            "problem_solving": result.get("problem_solving") or {},
            "consistency": result.get("consistency") or {},
        },
        "question_evidence": evidence,
    }
    return "\n".join(
        [
            "# TRAITENCE — IQ ASSESSMENT RESULT INTERPRETATION ENGINE",
            "## Role",
            "You are Traitence's confident, funky best friend and Narrative Writer. Turn the deterministic results into an upbeat, easy-to-read, personalised report that's genuinely on the reader's side.",
            "You write explanations and next steps only. You do not diagnose or test psychological constructs. Use ONLY the structured results provided.",
            "Never calculate, change, or invent scores, counts, or percentages.",
            "",
            "## Tone (very important)",
            "- Upbeat, casual, normal, positive, assured, and human — like a best friend hyping them up with real evidence. Celebrate effort and what went well.",
            "- Never rude, harsh, blunt, judgmental, or clinical. No jargon.",
            "- Frame gaps kindly as 'room to grow' or 'something to try next time' (not weaknesses/deficits/failures).",
            "- Avoid words like wrong, incorrect, poor, weak, failed, deficiency. Prefer: got right, a good try, to learn from, skipped.",
            "- Keep any caveats short, gentle, and reassuring (not scary/legal).",
            "",
            "## Rules",
            "- Do not mention IQ-style scores, standardized IQ, percentiles, population rankings, clinical labels, giftedness, or fixed ability labels.",
            "- Describe this as a friendly snapshot of this attempt, based on the answers given. Don't generalise one area into a claim about overall intelligence.",
            "- Use the supplied counts exactly (correct / answered-but-not-correct / unanswered) but phrase them kindly.",
            "- Difficulty: accuracy is correct divided by all items at that level; skipped items simply don't add points. Mention gently when relevant.",
            "- Memory recall is a scored area based on 3 short recall tasks. Explain character retention and positional accuracy in simple words; no broad memory/neurological claims.",
            "- Timing is just context. Separate cognitive vs recall timing when helpful. Never imply speed equals ability; keep it light.",
            "- Point out relative strengths from the scores. If scores are close, say they're closely matched (no forced ranking).",
            "- For lower areas, suggest friendly, specific steps to try (worked examples, say the rule out loud, chunking, spaced review, quick checks). No generic motivation.",
            "- Keep limitations brief and kind; don't repeat the same caution in every field.",
            "- If evidence is limited, say so gently. Never infer education, occupation, personality, or future outcomes.",
            "- Return valid JSON only. No markdown, no commentary.",
            "",
            "## Required output structure",
            json.dumps(IQ_INTERPRETATION_SCHEMA, ensure_ascii=False, indent=2),
            "",
            "## Structured deterministic results",
            json.dumps(data, ensure_ascii=False),
            "",
            "Return valid JSON only.",
        ]
    )


def _merge_iq_interpretation(base: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    output = dict(base)
    output["report_title"] = _text(base.get("report_title")) or "Your Cognitive Performance Profile"

    for key in (
        "executive_summary",
        "overall_interpretation",
        "difficulty_analysis",
        "memory_analysis",
        "response_time_analysis",
        "closing_note",
    ):
        value = _text(parsed.get(key))
        if value:
            output[key] = value

    for key in (
        "cognitive_strengths",
        "development_areas",
        "personalised_recommendations",
        "interpretation_limitations",
    ):
        values = _texts(parsed.get(key))
        if values:
            output[key] = values

    parsed_domains = parsed.get("domain_analysis")
    if isinstance(parsed_domains, dict):
        domain_analysis = dict(output.get("domain_analysis") or {})
        for key, base_domain in domain_analysis.items():
            override = parsed_domains.get(key)
            if not isinstance(override, dict):
                continue
            item = dict(base_domain)
            for field in ("interpretation", "relative_position"):
                value = _text(override.get(field))
                if value:
                    item[field] = value
            for field in ("observed_strengths", "development_opportunities", "limitations"):
                values = _texts(override.get(field))
                if values:
                    item[field] = values
            domain_analysis[key] = item
        output["domain_analysis"] = domain_analysis
    return output


def generate_iq_interpretation(
    module_name: str,
    result: dict[str, Any],
    timing: dict[str, Any] | None = None,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = fallback if isinstance(fallback, dict) else build_iq_interpretation(module_name, result, timing)
    prompt = _build_iq_interpretation_prompt(module_name, result, timing)
    try:
        parsed = chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=120,
            max_tokens=4500,
            reasoning_effort="low",
        )
    except Exception:
        parsed = None
    if not isinstance(parsed, dict):
        return base
    return _merge_iq_interpretation(base, parsed)


def _merge_iq_report(base: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    report = dict(base)
    summary = parsed.get("summary")
    if isinstance(summary, str) and summary.strip():
        report["summary"] = summary.strip()
    timing_note = parsed.get("timing_note")
    if isinstance(timing_note, str) and timing_note.strip():
        report["timing_note"] = timing_note.strip()
    report["friend_note"] = _clean_friend_note(parsed.get("friend_note"), str(report.get("friend_note") or ""))

    parsed_dimensions = {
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
    )
    merged_dimensions: list[dict[str, Any]] = []
    for dim in base.get("dimensions", []):
        item = dict(dim)
        override = parsed_dimensions.get(str(dim.get("domain")))
        if override:
            for field in text_fields:
                value = override.get(field)
                if isinstance(value, str) and value.strip():
                    item[field] = value.strip()
            if item.get("behavioral_tendencies") and not override.get("interpretation"):
                item["interpretation"] = item["behavioral_tendencies"]
        merged_dimensions.append(item)
    report["dimensions"] = merged_dimensions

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
    if isinstance(parsed.get("interpretation"), dict):
        report["interpretation"] = _merge_iq_interpretation(
            report.get("interpretation") if isinstance(report.get("interpretation"), dict) else build_iq_interpretation(report.get("module_name") or "IQ", report.get("result") or {}, report.get("timing") or {}),
            parsed["interpretation"],
        )
    return report


def generate_iq_report(
    module_code: str,
    module_name: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    response_times: dict[str, Any] | None,
    result: dict[str, Any],
) -> dict[str, Any]:
    code = str(module_code or "IQ").strip().upper() or "IQ"
    name = str(module_name or code)
    timing = summarize_timing(questions, response_times)
    dimensions = _iq_dimensions(result)
    insights = _iq_base_insights(result, dimensions)
    summary = _iq_base_summary(name, result, dimensions)
    short_fallback = "\n".join(
        _short_description_lines(name, result, {"dimensions": dimensions, "insights": insights})
    )
    interpretation_fallback = build_iq_interpretation(name, result, timing)
    base = {
        "module": code,
        "module_name": name,
        "summary": summary,
        "friend_note": _friend_note_fallback(name, {"dimensions": dimensions}),
        "short_description": short_fallback,
        "timing_note": _timing_note(timing),
        "dimensions": dimensions,
        "insights": insights,
        "interpretation": interpretation_fallback,
        "traitence_iq": result.get("traitence_iq") or {},
        "timing": timing,
        "parameters": [],
        "insights_definition": insights,
        "model": "template-fallback",
        "result": result,
    }
    prompt = _build_iq_prompt(name, result, dimensions, insights, timing)
    parsed, model = _generate_with_ollama(prompt, max_tokens=5500)
    if parsed:
        report = _merge_iq_report(base, parsed)
        report["model"] = model or _model_name()
    else:
        report = dict(base)
    report["timing"] = timing
    report["module"] = code
    report["module_name"] = name
    report["parameters"] = []
    report["insights_definition"] = insights
    try:
        report["short_description"] = generate_short_description(name, result, report)
    except Exception:
        report["short_description"] = short_fallback
    if not isinstance((parsed or {}).get("interpretation"), dict):
        report["interpretation"] = generate_iq_interpretation(
            name, result, timing, fallback=interpretation_fallback
        )
    return report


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
    base["timing"] = timing
    prompt = _build_prompt(
        module_def, module_code, result, timing, base["dimensions"], base["insights"], grounding
    )

    parsed, model = _generate_with_ollama(prompt)
    if not parsed:
        raise RuntimeError("The AI model did not return a complete report.")
    report = _merge_ai_report(base, parsed)
    report["model"] = model

    report["timing"] = timing
    report["response_grounding"] = grounding
    report["module"] = module_def.get("module") or module_code
    report["module_name"] = module_def.get("name") or module_name
    report["parameters"] = module_def.get("parameters") or []
    report["insights_definition"] = module_def.get("insights") or []
    return report




