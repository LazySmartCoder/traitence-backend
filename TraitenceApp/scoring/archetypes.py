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

ARCHETYPE_DISCLAIMER = "A symbolic reflection of this attempt's pattern; not a standardized IQ score, clinical evaluation, fixed type, or validated intelligence classification."
HISTORICAL_DISCLAIMER = "Historical illustration only. This figure was not assessed by Traitence, and no score or profile is attributed to them. A reflection lens, not evidence of similarity, diagnosis, equivalence, or endorsement."
MAX_NAME_ATTEMPTS = 4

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


def _relative_pattern_note(scores: dict[str, float]) -> str:
    reasoning = {
        key: value
        for key, value in scores.items()
        if key in ("logical_reasoning", "numerical_reasoning", "abstract_reasoning", "verbal_reasoning")
    }
    if not reasoning:
        return "I couldn't see enough domain data from this attempt, so take this as a gentle reflection prompt, not a fixed label."

    ranked = sorted(reasoning.items(), key=lambda item: item[1], reverse=True)
    spread = ranked[0][1] - ranked[-1][1]
    top_label = ARCHETYPE_DOMAIN_LABELS.get(ranked[0][0], ranked[0][0].replace("_", " "))
    bottom_label = ARCHETYPE_DOMAIN_LABELS.get(ranked[-1][0], ranked[-1][0].replace("_", " "))

    if spread <= 2:
        return (
            f"Your thinking areas came through pretty evenly this time, with {top_label} and {bottom_label} sitting close together. "
            "That balance is a real strength - it means you have more than one way to approach a problem."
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


def _answer_lines(questions: list[dict[str, Any]], answers: dict[str, Any], limit: int = 60) -> list[str]:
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
    return trace


def _call_ai(prompt: str) -> dict[str, Any] | None:
    try:
        return chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=120,
            max_tokens=1400,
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


def _fallback_archetype(scores: dict[str, float], relative_note: str) -> dict[str, Any]:
    entry = _pick_popular(POPULAR_ARCHETYPES, scores)
    wikipedia = _resolve_identity(str(entry["search"]), str(entry["name"]))
    domain_label = ARCHETYPE_DOMAIN_LABELS.get(str(entry["domains"][0]), "thinking")
    candidate = {
        "name": entry["name"],
        "tagline": entry["tagline"],
        "description": f"{entry['name']} is a symbolic reflection of this attempt's pattern.",
        "what": f"This archetype reflects how this attempt leaned on {domain_label}.",
        "why": relative_note,
        "how": "Use this as a mirror, not a box. Notice where this pattern shows up this week, then compare it with your domain scores.",
    }
    item = _pack_archetype(candidate, wikipedia, relative_note)
    item["name"] = str(entry["name"])
    item["id"] = _slug(str(entry["name"]))
    item["image_query"] = entry["search"]
    item["image_search"] = entry["search"]
    item["source_status"] = "wikipedia_verified" if wikipedia.get("image_url") else "traitence_fallback"
    return item


def _fallback_figure(scores: dict[str, float], relative_note: str) -> dict[str, Any]:
    entry = _pick_popular(POPULAR_FIGURES, scores)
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
) -> str:
    lines = [
        "You are a warm, emotionally intelligent older-brother voice writing for a Traitence assessment result.",
        f"Module: {module_name} ({module_code}).",
        "Task: identify one symbolic archetype name AND one real historical figure name for this person, based only on this attempt.",
        "Do NOT pick from a fixed preset list. Choose freely; the names below are only examples of a good Wikipedia search query.",
        "WIKIPEDIA SEARCH RULE:",
        "- Give each identity a display name and an image_search: a short query that Wikipedia's own search would find. It does not have to be an exact page title; we resolve it through the Wikipedia API and use the first matching page with a lead photo.",
        "- Good archetype queries: 'Logic', 'Mathematics', 'Pattern', 'Memory', 'Language', 'Chess', 'Cartographer', 'Architecture'. A warm display name such as 'The Logician' or 'The Pattern Weaver' is welcome.",
        "- Good historical-figure queries: 'Albert Einstein', 'Ada Lovelace', 'Alan Turing', 'Srinivasa Ramanujan', 'Leonardo da Vinci', 'Marie Curie', 'Hypatia', 'Jane Austen'. Use the person's full name for both name and image_search.",
        "- Popular figures are reflection lenses only: never state or imply their IQ, giftedness, superiority, or that the user is similar to them.",
        "- If you cannot think of a real, well-known query, return an empty string for that name instead of inventing one.",
        "- Never reuse a rejected name or search query.",
        "Tone rules:",
        "- Sound like a caring big brother: honest, encouraging, grounded, human. No clinical tone, no hype, no generic filler.",
        "- Celebrate what came naturally; be gentle about what was quieter. Never shame, never call weak/poor.",
        "- Be specific to THESE scores and answer patterns.",
        "Safety rules:",
        "- Archetype is a metaphor for this attempt's pattern, not a scientific type, diagnosis, fixed trait, or ranking of intelligence.",
        "- Historical figure is a reflection lens only. NEVER claim the person is similar to, equivalent to, or shares abilities with that figure.",
        "- Do not say standardized IQ, giftedness, superiority, percentiles, or future success. If using the Traitence score, call it 'your Traitence result' and use only the supplied number.",
        "Writing rules:",
        "- archetype.tagline/description: short and warm.",
        "- archetype.what: 1-2 sentences on what this represents in this attempt.",
        "- archetype.why: 1-2 sentences tracing it to the real evidence: name the relatively higher area and the relatively quieter area (or the evenness), refer to the Traitence result/score, and how the raw answers leaned. End with a gentle reminder that it is a snapshot, not a fixed label.",
        "- archetype.how: 1-2 sentences with one small practical real-life step.",
        "- historical_figure.role/story: factual, respectful, 1-2 sentences.",
        "- historical_figure.what/why/how: same structure; connect the figure's lens to this attempt's pattern without claiming similarity.",
        '- Return ONLY JSON: {"archetype":{"name":"","image_search":"","tagline":"","description":"","what":"","why":"","how":""},"historical_figure":{"name":"","image_search":"","role":"","story":"","domain":"","what":"","why":"","how":""}}',
        "",
        "Domain scores (0-100):",
        json.dumps(scores, ensure_ascii=False),
        "",
        "Traitence result trace (use this, do not invent numbers):",
        json.dumps(trace, ensure_ascii=False),
        "",
        "Deterministic pattern note (for grounding):",
        relative_note,
        "",
        "Raw answers (sample; trace your reasoning to these):",
        *(answer_lines or ["- (no answers provided)"]),
    ]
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
        "theme": "Architecture of thought",
        "disclaimer": ARCHETYPE_DISCLAIMER,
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
    default_domain = ranked[0][0] if ranked else "logical_reasoning"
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
) -> dict[str, Any]:
    scores = _scores(result)
    relative_note = _relative_pattern_note(scores)
    trace = _result_trace(result)
    answer_lines = _answer_lines(questions, answers, limit=60)

    if not use_ai:
        return {}

    selected_arch: dict[str, Any] | None = None
    selected_figure: dict[str, Any] | None = None
    rejected_arch: list[str] = []
    rejected_figure: list[str] = []

    for _ in range(MAX_NAME_ATTEMPTS):
        prompt = _selection_prompt(
            module_name,
            module_code,
            scores,
            trace,
            relative_note,
            answer_lines,
            rejected_arch,
            rejected_figure,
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
                        selected_arch = _pack_archetype(candidate, wikipedia, relative_note)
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
        selected_arch = _fallback_archetype(scores, relative_note)
    if selected_figure is None:
        selected_figure = _fallback_figure(scores, relative_note)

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
