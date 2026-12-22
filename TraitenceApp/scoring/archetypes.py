from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

from ..llm import chat_completion_json
from .wiki_images import verify_wikipedia_page


ARCHETYPE_DOMAIN_LABELS = {
    "logical_reasoning": "logical reasoning",
    "numerical_reasoning": "numerical reasoning",
    "abstract_reasoning": "abstract pattern reasoning",
    "verbal_reasoning": "verbal reasoning",
    "problem_solving": "problem solving",
    "memory_recall": "the recall exercises",
}

MODULE_THEMES = {
    "AM": "Cosmic phenomena",
    "BA": "Forest animals",
    "CA": "Precious stones",
    "CLO": "Voyagers and navigation",
    "CQ": "Creative professions",
    "CSE": "Wild cats",
    "DMA": "Chess pieces",
    "DPT": "Symbolic masks",
    "DSC": "Historical training and martial roles",
    "EM": "Enterprise pioneers",
    "EQ": "Natural elements",
    "FA": "Optical instruments",
    "IQ": "Architecture of thought",
    "LP": "Royal and civic roles",
    "MR": "Trees",
    "PA": "Mythic roles",
    "PSY": "Celestial bodies",
    "RI": "Flowers",
    "SM": "Landscapes",
    "SQ": "Birds",
}

ARCHETYPE_DISCLAIMER = "A symbolic reflection of this attempt's pattern; not a standardized IQ score, clinical evaluation, fixed type, or validated intelligence classification."
GENERIC_ARCHETYPE_DISCLAIMER = "A symbolic reflection of this attempt's answers; not a validated personality type, clinical evaluation, fixed label, or measure of your worth."
HISTORICAL_DISCLAIMER = "Historical illustration only. This figure was not assessed by Traitence, and no score or profile is attributed to them. A reflection lens, not evidence of similarity, diagnosis, equivalence, or endorsement."
MAX_NAME_ATTEMPTS = 2

POPULAR_ARCHETYPES = [
    {"name": "The Logician", "search": "Logic", "domains": ["logical_reasoning"], "tagline": "One clear step at a time"},
    {"name": "The Numerist", "search": "Mathematics", "domains": ["numerical_reasoning"], "tagline": "Comfortable with numbers"},
    {"name": "The Pattern Weaver", "search": "Pattern", "domains": ["abstract_reasoning"], "tagline": "Spots the shape behind the details"},
    {"name": "The Wordsmith", "search": "Language", "domains": ["verbal_reasoning"], "tagline": "Thinks in precise language"},
    {"name": "The Memory Architect", "search": "Memory", "domains": ["memory_recall"], "tagline": "Builds structures for recall"},
]

POPULAR_FIGURES = [
    {"name": "Srinivasa Ramanujan", "search": "Srinivasa Ramanujan", "role": "Mathematics", "domains": ["numerical_reasoning"]},
    {"name": "Alan Turing", "search": "Alan Turing", "role": "Logic & computing", "domains": ["logical_reasoning"]},
    {"name": "Leonardo da Vinci", "search": "Leonardo da Vinci", "role": "Art & invention", "domains": ["abstract_reasoning"]},
    {"name": "Jane Austen", "search": "Jane Austen", "role": "Literature", "domains": ["verbal_reasoning"]},
    {"name": "Hermann Ebbinghaus", "search": "Hermann Ebbinghaus", "role": "Memory research", "domains": ["memory_recall"]},
    {"name": "Albert Einstein", "search": "Albert Einstein", "role": "Physics", "domains": []},
    {"name": "Ada Lovelace", "search": "Ada Lovelace", "role": "Computing", "domains": []},
]

GENERIC_ARCHETYPES = [
    {"name": "The Compass", "search": "Compass", "tagline": "Finds a direction and keeps checking it"},
    {"name": "The Lantern", "search": "Lantern", "tagline": "Keeps a steady light going"},
    {"name": "The Lighthouse", "search": "Lighthouse", "tagline": "Notices what is coming and steadies the course"},
    {"name": "The Prism", "search": "Prism", "tagline": "Sees the same thing from more than one angle"},
    {"name": "The Bridge", "search": "Bridge", "tagline": "Connects one idea to the next"},
    {"name": "The Seed", "search": "Seed", "tagline": "Small, deliberate steps that grow"},
]

GENERIC_FIGURES = [
    {"name": "Marie Curie", "search": "Marie Curie", "role": "Physics & chemistry"},
    {"name": "Charles Darwin", "search": "Charles Darwin", "role": "Natural history"},
    {"name": "Maya Angelou", "search": "Maya Angelou", "role": "Literature & civil rights"},
    {"name": "Nikola Tesla", "search": "Nikola Tesla", "role": "Engineering & invention"},
    {"name": "Florence Nightingale", "search": "Florence Nightingale", "role": "Nursing & statistics"},
    {"name": "Mahatma Gandhi", "search": "Mahatma Gandhi", "role": "Nonviolent leadership"},
    {"name": "Richard Feynman", "search": "Richard Feynman", "role": "Physics & teaching"},
    {"name": "Jane Goodall", "search": "Jane Goodall", "role": "Primatology & observation"},
]


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")
    return value or "reflection"


def _scores(result: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for domain, data in (result.get("domains") or {}).items():
        try:
            out[str(domain)] = float((data or {}).get("score") or 0)
        except (TypeError, ValueError):
            continue
    for key in ("problem_solving", "consistency"):
        data = result.get(key)
        if not isinstance(data, dict):
            continue
        try:
            out[key] = float(data.get("score") or 0)
        except (TypeError, ValueError):
            continue
    memory = result.get("memory")
    if isinstance(memory, dict):
        for key in ("sequential_memory_score", "memory_retention_percent"):
            if memory.get(key) is None:
                continue
            try:
                out["memory_recall"] = float(memory.get(key) or 0)
                break
            except (TypeError, ValueError):
                continue
    return out


def _label_map(module_def: dict[str, Any] | None) -> dict[str, str]:
    labels: dict[str, str] = {}
    for parameter in ((module_def or {}).get("parameters") or []):
        if not isinstance(parameter, dict):
            continue
        domain = parameter.get("domain")
        label = parameter.get("label")
        if domain and label:
            labels[str(domain)] = str(label)
    return labels


def _pretty_label(domain: str, labels: dict[str, str]) -> str:
    return labels.get(domain) or ARCHETYPE_DOMAIN_LABELS.get(domain) or str(domain).replace("_", " ")


def _relative_pattern_note(scores: dict[str, float], labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    if not scores:
        return "I couldn't see enough domain data from this attempt, so take this as a gentle reflection prompt, not a fixed label."

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    spread = ranked[0][1] - ranked[-1][1]
    top_label = _pretty_label(ranked[0][0], labels)
    bottom_label = _pretty_label(ranked[-1][0], labels)

    if spread <= 2:
        return (
            f"Your scores came through pretty evenly this time, with {top_label} and {bottom_label} sitting close together. "
            "That balance is a real strength - it means you have more than one way to approach this."
        )
    if spread <= 5:
        return (
            f"Your scores were fairly close overall, with {top_label} showing up a bit more naturally and {bottom_label} being a good place to build confidence. "
            "Nothing here boxes you in; it's just a snapshot of how this attempt felt."
        )
    return (
        f"What really showed up for you this time was {top_label} - that felt like your natural gear. "
        f"{bottom_label.capitalize()} didn't shine as brightly here, but that's not a weakness; it's just an area you can grow into at your own pace. "
        "This is only a snapshot of this attempt, not a label on who you are."
    )


def _answer_lines(questions: list[dict[str, Any]], answers: dict[str, Any], limit: int = 20) -> list[str]:
    answer_map = {str(k): v for k, v in (answers or {}).items()}
    lines: list[str] = []
    for q in questions[:limit]:
        number = str(q.get("number"))
        if number not in answer_map:
            continue
        selected = answer_map[number]
        text = q.get("question") or q.get("text") or q.get("prompt") or ""
        selected_text = selected
        options = q.get("options")
        if isinstance(options, list):
            try:
                if isinstance(selected, int) or (isinstance(selected, str) and str(selected).isdigit()):
                    index = int(selected)
                    if 0 <= index < len(options):
                        option = options[index]
                        selected_text = option.get("text") if isinstance(option, dict) else option
            except Exception:
                pass
            for option in options:
                if isinstance(option, dict):
                    if str(option.get("value")) == str(selected) or str(option.get("id")) == str(selected):
                        selected_text = option.get("text") or option.get("label") or selected_text
                elif str(option) == str(selected):
                    selected_text = option
        domain = q.get("domain") or ""
        lines.append(f"- [{domain}] Q{number}: {text} | answer: {selected_text}")
    return lines


def _clean_text(value: Any, fallback: str = "") -> str:
    if isinstance(value, str) and value.strip():
        return " ".join(value.strip().split())
    return fallback


def _result_trace(result: dict[str, Any]) -> dict[str, Any]:
    overall = result.get("overall") or {}
    accuracy = result.get("accuracy") or {}
    memory = result.get("memory") or {}
    trace: dict[str, Any] = {
        "overall_weighted_cognitive_score": overall.get("weighted_cognitive_score"),
        "overall_score": overall.get("score"),
        "total_questions": overall.get("total_questions"),
        "answered": overall.get("answered"),
        "correct": overall.get("correct"),
        "accuracy_percent": accuracy.get("overall_accuracy_percent"),
        "cognitive_accuracy_percent": accuracy.get("cognitive_accuracy_percent"),
        "problem_solving_score": (result.get("problem_solving") or {}).get("score"),
        "consistency_score": (result.get("consistency") or {}).get("score"),
        "memory_recall": {
            "score": memory.get("sequential_memory_score"),
            "retention_percent": memory.get("memory_retention_percent"),
            "positional_accuracy_percent": memory.get("average_positional_accuracy_percent"),
        },
    }
    traitence_iq = result.get("traitence_iq")
    if isinstance(traitence_iq, dict) and traitence_iq.get("score") is not None:
        trace["traitence_iq"] = {
            "name": traitence_iq.get("name") or "IQ by Traitence",
            "score": traitence_iq.get("score"),
            "scale_min": traitence_iq.get("scale_min"),
            "scale_max": traitence_iq.get("scale_max"),
            "note": "Traitence assessment score for this attempt; not a standardized clinical IQ score.",
        }
    return {key: value for key, value in trace.items() if value is not None and value != {}}


def _report_context(report: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(report, dict):
        return {}
    dimensions = report.get("dimensions") or []
    if isinstance(dimensions, list):
        ranked = sorted(
            (item for item in dimensions if isinstance(item, dict)),
            key=lambda item: float(item.get("score") or 0),
            reverse=True,
        )
    else:
        ranked = []
    insights = report.get("insights") or []
    if isinstance(insights, list):
        insight_lines = [
            _clean_text((item or {}).get("title"), "") or _clean_text((item or {}).get("text"), "")
            for item in insights[:8]
            if isinstance(item, dict)
        ]
        insight_lines = [line for line in insight_lines if line]
    else:
        insight_lines = []
    return {
        "summary": _clean_text(report.get("summary"))[:1200],
        "friend_note": _clean_text(report.get("friend_note"))[:600],
        "timing_note": _clean_text(report.get("timing_note"))[:400],
        "short_description": _clean_text(report.get("short_description"))[:600],
        "strongest_dimensions": [
            {"label": item.get("label"), "score": item.get("score")} for item in ranked[:3]
        ],
        "quieter_dimensions": [
            {"label": item.get("label"), "score": item.get("score")} for item in ranked[-2:]
        ],
        "insight_themes": insight_lines,
    }


def _call_ai(prompt: str) -> dict[str, Any] | None:
    try:
        return chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=120,
            max_tokens=1100,
            reasoning_effort="low",
        )
    except Exception:
        return None


def _resolve_identity(query: str, name: str = "") -> dict[str, Any]:
    for candidate in (query, name):
        if not candidate:
            continue
        page = verify_wikipedia_page(candidate)
        if page:
            return page
    search = quote((query or name or "thinking").strip())
    return {
        "title": name or query,
        "image_url": None,
        "page_url": f"https://en.wikipedia.org/w/index.php?search={search}",
    }


def _pick_popular(items: list[dict[str, Any]], scores: dict[str, float]) -> dict[str, Any]:
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    for domain, _ in ranked:
        for item in items:
            if domain in item.get("domains", []):
                return item
    return items[int(sum(scores.values())) % len(items)]


def _fallback_archetype(
    scores: dict[str, float],
    relative_note: str,
    module_code: str,
    labels: dict[str, str],
    theme: str,
) -> dict[str, Any]:
    is_iq = module_code.upper() == "IQ"
    entries = POPULAR_ARCHETYPES if is_iq else GENERIC_ARCHETYPES
    if is_iq:
        entry = _pick_popular(entries, scores)
        domain_label = ARCHETYPE_DOMAIN_LABELS.get(str(entry["domains"][0]), "thinking")
    else:
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        entry = entries[int(sum(scores.values()) + len(module_code)) % len(entries)]
        domain_label = _pretty_label(ranked[0][0], labels) if ranked else "your answers"
    wikipedia = _resolve_identity(str(entry["search"]), str(entry["name"]))
    candidate = {
        "name": entry["name"],
        "tagline": entry["tagline"],
        "description": f"{entry['name']} is a symbolic reflection of this attempt's pattern.",
        "what": f"This archetype reflects how this attempt leaned on {domain_label}.",
        "why": relative_note,
        "how": "Use this as a mirror, not a box. Notice where this pattern shows up this week, then compare it with your domain scores.",
    }
    item = _pack_archetype(candidate, wikipedia, relative_note, theme, module_code)
    item["name"] = str(entry["name"])
    item["id"] = _slug(str(entry["name"]))
    item["image_query"] = entry["search"]
    item["image_search"] = entry["search"]
    item["source_status"] = "wikipedia_verified" if wikipedia.get("image_url") else "traitence_fallback"
    return item


def _fallback_figure(
    scores: dict[str, float],
    relative_note: str,
    module_code: str,
) -> dict[str, Any]:
    is_iq = module_code.upper() == "IQ"
    entries = POPULAR_FIGURES if is_iq else GENERIC_FIGURES
    entry = _pick_popular(entries, scores) if is_iq else entries[(sum(scores.values()) + len(module_code) * 3) % len(entries)]
    wikipedia = _resolve_identity(str(entry["search"]), str(entry["name"]))
    candidate = {
        "name": entry["name"],
        "role": entry["role"],
        "story": f"{entry['name']} is known for work in {str(entry['role']).lower()}.",
        "what": f"A respectful look at {entry['name']}'s work in {str(entry['role']).lower()}.",
        "why": f"{relative_note} Treat this figure as a spark of inspiration, not proof you're alike.",
        "how": "Pick one small habit from this lens and try it out in something real this week.",
    }
    item = _pack_figure(candidate, wikipedia, relative_note, scores)
    item["image_query"] = entry["search"]
    item["image_search"] = entry["search"]
    item["source_status"] = "wikipedia_verified" if wikipedia.get("image_url") else "traitence_fallback"
    return item


def _selection_prompt(
    module_name: str,
    module_code: str,
    scores: dict[str, float],
    trace: dict[str, Any],
    relative_note: str,
    answer_lines: list[str],
    rejected_archetype: list[str],
    rejected_figure: list[str],
    labels: dict[str, str],
    theme: str,
    report_context: dict[str, Any],
    module_def: dict[str, Any] | None,
) -> str:
    is_iq = module_code.upper() == "IQ"
    domain_labels = [f"- {key}: {_pretty_label(key, labels)}" for key in scores]
    parameters = []
    for parameter in ((module_def or {}).get("parameters") or []):
        if not isinstance(parameter, dict):
            continue
        parameters.append(
            f"- {parameter.get('label') or parameter.get('domain')}: low = {parameter.get('low')}; high = {parameter.get('high')}"
        )
    lines = [
        "You are the reader's confident, funky best friend writing for a Traitence assessment result.",
        f"Module: {module_name} ({module_code}). Creative universe for this module: {theme}.",
        "Task: invent ONE fresh symbolic archetype AND choose ONE real, well-known historical figure for THIS person, based only on the evidence below.",
        "Make it feel like someone really read their answers and result: specific, surprising, warm, and unmistakably theirs - never a generic horoscope.",
        "Do NOT pick from a fixed preset list and do NOT copy the example names. Choose freely so the pairing feels genuinely personal.",
        "WIKIPEDIA SEARCH RULE:",
        "- Give each identity a display name and an image_search: a short query that Wikipedia's own search would find with a lead photo. It does not have to be an exact page title; we resolve it through the Wikipedia API and use the first matching page with a lead photo.",
        f"- For the archetype, draw from the '{theme}' universe (or a concrete, Wikipedia-searchable symbol that fits {module_name}). A warm display name like 'The Telescope', 'The Compass' or 'The Lighthouse' is welcome, but invent one that matches THIS pattern.",
        "- For the historical figure, use a real, well-known person's full name for both name and image_search, and pick someone whose documented work genuinely echoes this attempt's pattern (try to be fresh, not the same handful of famous names every time).",
        "- Popular figures are reflection lenses only: never state or imply IQ, giftedness, superiority, or that the user is similar to them.",
        "- If you cannot think of a real, well-known query, return an empty string for that name instead of inventing one.",
        "- Never reuse a rejected name or search query.",
        "Tone rules:",
        "- Sound like a funky, loyal best friend: honest, upbeat, normal, positive, assured, grounded, human. No clinical tone, no empty hype, no generic filler.",
        "- Celebrate what came naturally with real confidence; be casual and kind about what was quieter. Never shame, never call weak/poor.",
        "- Be specific to THESE scores, THIS narrative, and THESE raw answers. Mention a concrete dimension label and at least one actual answer theme.",
        "Safety rules:",
        "- Archetype is a metaphor for this attempt's pattern, not a scientific type, diagnosis, fixed trait, or ranking of intelligence.",
        "- Historical figure is a reflection lens only. NEVER claim the person is similar to, equivalent to, or shares abilities with that figure.",
        "- Do not say standardized IQ, giftedness, superiority, percentiles, or future success, and do not present self-reported answers as a validated ability score. If using the Traitence score, call it 'your Traitence result' and use only the supplied number.",
        "Writing rules:",
        "- archetype.theme: 2-4 words naming this symbol's world, e.g. 'Optical instruments' or 'Natural elements'.",
        "- archetype.tagline/description: short and warm, with a little spark.",
        "- archetype.what: 1-2 sentences on what this represents in this attempt.",
        "- archetype.why: 2-3 sentences tracing it to the real evidence: name the relatively higher area and the relatively quieter area (or the evenness), refer to the Traitence result/score, and describe how the raw answers leaned. End with a gentle reminder that it is a snapshot, not a fixed label.",
        "- archetype.how: 1-2 sentences with one small practical real-life step.",
        "- historical_figure.role/story: factual, respectful, 1-2 sentences.",
        "- historical_figure.what/why/how: same structure; connect the figure's documented lens to this attempt's pattern without claiming similarity.",
        '- Return ONLY JSON: {"archetype":{"name":"","image_search":"","theme":"","tagline":"","description":"","what":"","why":"","how":""},"historical_figure":{"name":"","image_search":"","role":"","story":"","domain":"","what":"","why":"","how":""}}',
        "",
        "Dimension scores (0-100) and their labels (use these exact labels):",
        json.dumps(scores, ensure_ascii=False),
        "",
        "Dimension label guide:",
        *domain_labels,
    ]
    if parameters:
        lines.extend(["", "What the dimension poles mean:", *parameters[:8]])
    if report_context:
        lines.extend(["", "AI report narrative for this attempt (stay consistent with it):", json.dumps(report_context, ensure_ascii=False)])
    lines.extend([
        "",
        "Traitence result trace (use this, do not invent numbers):",
        json.dumps(trace, ensure_ascii=False),
        "",
        "Deterministic pattern note (for grounding):",
        relative_note,
        "",
        "Raw answers (sample; trace your reasoning to these):",
        *(answer_lines or ["- (no answers provided)"]),
    ])
    if rejected_archetype:
        lines.extend(["", "Rejected archetype names (never suggest these again):", ", ".join(rejected_archetype)])
    if rejected_figure:
        lines.extend(["", "Rejected historical figure names (never suggest these again):", ", ".join(rejected_figure)])
    lines.extend(["", "Return JSON only."])
    return "\n".join(lines)


def _remember_rejected(items: list[str], name: str) -> None:
    value = name.strip()
    if value and value not in items:
        items.append(value)


def _pack_archetype(
    candidate: dict[str, Any],
    wikipedia: dict[str, Any],
    relative_note: str,
    theme: str = "Architecture of thought",
    module_code: str = "IQ",
) -> dict[str, Any]:
    name = _clean_text(candidate.get("name")) or _clean_text(wikipedia.get("title"), "Reflective thinker")
    description = _clean_text(
        candidate.get("description"),
        f"{name} is a symbolic reflection of the pattern in this attempt.",
    )
    item = {
        "id": _slug(name),
        "name": name,
        "tagline": _clean_text(candidate.get("tagline")),
        "description": description,
        "theme": _clean_text(candidate.get("theme"), theme),
        "disclaimer": ARCHETYPE_DISCLAIMER if module_code.upper() == "IQ" else GENERIC_ARCHETYPE_DISCLAIMER,
        "relative_note": relative_note,
        "image_path": "",
        "image_query": name,
        "image_search": name,
        "image_url": wikipedia.get("image_url"),
        "wikipedia_title": wikipedia.get("title") or name,
        "source_url": wikipedia.get("page_url"),
        "source_status": "wikipedia_verified",
        "profile": {},
    }
    item["guide_what"] = _clean_text(candidate.get("what"), description)
    item["guide_why"] = _clean_text(candidate.get("why"), relative_note)
    item["guide_how"] = _clean_text(
        candidate.get("how"),
        "Use this as a mirror, not a box. Notice where this pattern shows up in your day-to-day, then look at your domain scores for the full picture.",
    )
    return item


def _pack_figure(
    candidate: dict[str, Any],
    wikipedia: dict[str, Any],
    relative_note: str,
    scores: dict[str, float],
) -> dict[str, Any]:
    name = _clean_text(wikipedia.get("title"), _clean_text(candidate.get("name")))
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    default_domain = ranked[0][0] if ranked else "general"
    story = _clean_text(
        candidate.get("story"),
        f"{name} is used here as a respectful historical reflection lens, not as a comparison.",
    )
    item = {
        "id": _slug(name),
        "name": name,
        "role": _clean_text(candidate.get("role"), "Historical figure"),
        "domain": _clean_text(candidate.get("domain"), default_domain),
        "story": story,
        "image_path": "",
        "image_query": name,
        "image_search": name,
        "image_url": wikipedia.get("image_url"),
        "wikipedia_title": wikipedia.get("title") or name,
        "source_url": wikipedia.get("page_url"),
        "source_status": "wikipedia_verified",
        "disclaimer": HISTORICAL_DISCLAIMER,
    }
    item["guide_what"] = _clean_text(candidate.get("what"), story)
    item["guide_why"] = _clean_text(
        candidate.get("why"),
        f"{relative_note} Think of this figure as a spark of inspiration, not proof you're like this person.",
    )
    item["guide_how"] = _clean_text(
        candidate.get("how"),
        "Pick one small habit from this lens and try it out in something real this week.",
    )
    item["connection"] = item["guide_why"]
    item["reflection"] = item["guide_how"]
    return item


def select_archetype_and_figure(
    module_code: str,
    module_name: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    result: dict[str, Any],
    use_ai: bool = True,
    fetch_media: bool = True,
    report: dict[str, Any] | None = None,
    module_def: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = str(module_code or "").strip().upper()
    labels = _label_map(module_def)
    theme = (
        _clean_text((module_def or {}).get("theme"))
        or MODULE_THEMES.get(key, "Symbols of human curiosity")
    )
    scores = _scores(result)
    relative_note = _relative_pattern_note(scores, labels)
    trace = _result_trace(result)
    answer_lines = _answer_lines(questions, answers, limit=20)
    report_context = _report_context(report)

    if not use_ai:
        return {}

    selected_arch: dict[str, Any] | None = None
    selected_figure: dict[str, Any] | None = None
    rejected_arch: list[str] = []
    rejected_figure: list[str] = []

    for _ in range(MAX_NAME_ATTEMPTS):
        prompt = _selection_prompt(
            module_name,
            key,
            scores,
            trace,
            relative_note,
            answer_lines,
            rejected_arch,
            rejected_figure,
            labels,
            theme,
            report_context,
            module_def,
        )
        parsed = _call_ai(prompt)
        if not isinstance(parsed, dict):
            continue

        if selected_arch is None:
            candidate = parsed.get("archetype")
            if isinstance(candidate, dict):
                name = _clean_text(candidate.get("name"))
                query = _clean_text(candidate.get("image_search") or candidate.get("image_query")) or name
                if name or query:
                    wikipedia = verify_wikipedia_page(query) or verify_wikipedia_page(name)
                    if wikipedia:
                        selected_arch = _pack_archetype(candidate, wikipedia, relative_note, theme, key)
                        selected_arch["image_query"] = query
                        selected_arch["image_search"] = query
                    else:
                        _remember_rejected(rejected_arch, name)
                        _remember_rejected(rejected_arch, query)

        if selected_figure is None:
            candidate = parsed.get("historical_figure")
            if isinstance(candidate, dict):
                name = _clean_text(candidate.get("name"))
                query = _clean_text(candidate.get("image_search") or candidate.get("image_query")) or name
                if name or query:
                    wikipedia = verify_wikipedia_page(query) or verify_wikipedia_page(name)
                    if wikipedia:
                        selected_figure = _pack_figure(candidate, wikipedia, relative_note, scores)
                        selected_figure["image_query"] = query
                        selected_figure["image_search"] = query
                    else:
                        _remember_rejected(rejected_figure, name)
                        _remember_rejected(rejected_figure, query)

        if selected_arch and selected_figure:
            break

    if selected_arch is None:
        selected_arch = _fallback_archetype(scores, relative_note, key, labels, theme)
    if selected_figure is None:
        selected_figure = _fallback_figure(scores, relative_note, key)

    out: dict[str, Any] = {}
    media_urls: dict[str, Any] = {}
    if selected_arch:
        out["archetype"] = selected_arch
        media_urls["archetype"] = {
            "id": selected_arch["id"],
            "name": selected_arch["name"],
            "image_url": selected_arch.get("image_url"),
            "image_query": selected_arch.get("image_query"),
            "source_url": selected_arch.get("source_url"),
        }
    if selected_figure:
        out["historical_figure"] = selected_figure
        media_urls["historical_figure"] = {
            "id": selected_figure["id"],
            "name": selected_figure["name"],
            "image_url": selected_figure.get("image_url"),
            "image_query": selected_figure.get("image_query"),
            "source_url": selected_figure.get("source_url"),
        }
    if media_urls:
        out["media_urls"] = media_urls
    return out
