from __future__ import annotations

import json
import math
import zlib
from pathlib import Path
from typing import Any

from django.conf import settings

from ..llm import chat_completion_json
from .wiki_images import build_media_urls


def _load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def load_module_archetypes(module_code: str) -> dict[str, Any]:
    key = (module_code or "").strip().upper()
    if not key:
        return {}
    base = Path(settings.BASE_DIR) / "Archetypes_and_Historical" / key
    return _load_json(base / "archetype.json")


def load_module_historical(module_code: str) -> dict[str, Any]:
    key = (module_code or "").strip().upper()
    if not key:
        return {}
    base = Path(settings.BASE_DIR) / "Archetypes_and_Historical" / key
    return _load_json(base / "historical.json")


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


ARCHETYPE_DOMAIN_LABELS = {
    "logical_reasoning": "logical reasoning",
    "numerical_reasoning": "numerical reasoning",
    "abstract_reasoning": "abstract pattern reasoning",
    "verbal_reasoning": "verbal reasoning",
    "problem_solving": "moderate and hard problem solving",
    "memory_recall": "the three recall exercises",
}


def _relative_pattern_note(scores: dict[str, float]) -> str:
    reasoning = {
        key: value
        for key, value in scores.items()
        if key in ("logical_reasoning", "numerical_reasoning", "abstract_reasoning", "verbal_reasoning")
    }
    if not reasoning:
        return "No domain data was available, so this archetype is only a neutral symbolic prompt."

    ranked = sorted(reasoning.items(), key=lambda item: item[1], reverse=True)
    spread = ranked[0][1] - ranked[-1][1]
    if spread <= 5:
        return "Your measured domains were closely matched in this attempt, so this archetype reflects a broadly even pattern rather than a clear standout."

    top_label = ARCHETYPE_DOMAIN_LABELS.get(ranked[0][0], ranked[0][0])
    bottom_label = ARCHETYPE_DOMAIN_LABELS.get(ranked[-1][0], ranked[-1][0])
    return (
        f"Within this attempt, {top_label} was the relatively higher area and {bottom_label} was comparatively lower. "
        "This is a symbolic reflection of the recorded pattern, not a fixed classification."
    )


def _nearest_archetype(archetypes: list[dict[str, Any]], scores: dict[str, float]) -> dict[str, Any] | None:

    best = None
    best_key = None
    for item in archetypes:
        profile = item.get("profile") or {}
        keys = [k for k in profile.keys() if k in scores]
        if not keys:
            continue
        dist = sum((float(scores[k]) - float(profile.get(k, 50))) ** 2 for k in keys) / len(keys)
        is_fallback = 0 if item.get("fallback") else 1
        stable = str(item.get("id") or "")
        key = (dist, is_fallback, stable)
        if best_key is None or key < best_key:
            best_key = key
            best = item
    if best is None:
        for item in archetypes:
            if item.get("fallback"):
                return item
        return archetypes[0] if archetypes else None
    return best


def _pick_historical(figures: list[dict[str, Any]], scores: dict[str, float], archetype: dict[str, Any] | None) -> dict[str, Any] | None:
    if not figures:
        return None
    # Prefer a domain the archetype emphasizes / highest score domain, rotate stably.
    domain = None
    if scores:
        domain = max(scores.items(), key=lambda kv: kv[1])[0]
    if archetype:
        profile = archetype.get("profile") or {}
        if profile:
            top = max(profile.items(), key=lambda kv: float(kv[1]) if isinstance(kv[1], (int, float)) else 0)[0]
            # prefer top archetype domain if scores missing/tied
            if not domain or scores.get(domain, 0) == scores.get(top, -1):
                domain = top
    eligible = [f for f in figures if f.get("domain") == domain] if domain else []
    pool = eligible or figures
    seed = f"{domain}|{(archetype or {}).get('id','')}|{len(scores)}"
    idx = zlib.crc32(seed.encode("utf-8")) % len(pool)
    return pool[idx]


def _answer_lines(questions: list[dict[str, Any]], answers: dict[str, Any], limit: int = 60) -> list[str]:
    answer_map = {str(k): v for k, v in (answers or {}).items()}
    lines: list[str] = []
    for q in questions[:limit]:
        num = str(q.get("number"))
        if num not in answer_map:
            continue
        sel = answer_map[num]
        text = q.get("question") or q.get("text") or q.get("prompt") or ""
        # resolve option text when possible
        sel_text = sel
        opts = q.get("options")
        if isinstance(opts, list):
            # options can be list of strings or dicts
            try:
                if isinstance(sel, int) or (isinstance(sel, str) and sel.isdigit()):
                    idx = int(sel)
                    if 0 <= idx < len(opts):
                        o = opts[idx]
                        sel_text = o.get("text") if isinstance(o, dict) else o
            except Exception:
                pass
            for o in opts:
                if isinstance(o, dict):
                    if str(o.get("value")) == str(sel) or str(o.get("id")) == str(sel):
                        sel_text = o.get("text") or o.get("label") or sel_text
        domain = q.get("domain") or ""
        lines.append(f"- [{domain}] Q{num}: {text} | answer: {sel_text}")
    return lines


def _call_ollama(prompt: str) -> dict[str, Any] | None:
    try:
        return chat_completion_json(
            [{"role": "user", "content": prompt}],
            timeout=90,
            max_tokens=600,
            reasoning_effort="low",
        )
    except Exception:
        return None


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
    arch_data = load_module_archetypes(module_code)
    hist_data = load_module_historical(module_code)
    archetypes = [a for a in (arch_data.get("archetypes") or []) if isinstance(a, dict)]
    figures = [f for f in (hist_data.get("figures") or []) if isinstance(f, dict)]
    if not archetypes and not figures:
        return {}

    chosen_arch = _nearest_archetype(archetypes, scores)
    chosen_fig = _pick_historical(figures, scores, chosen_arch)

    # Ask Ollama to pick best match using scores + raw answers; fall back to deterministic.
    if use_ai and (archetypes or figures):

        arch_options = [
            {"id": a.get("id"), "name": a.get("name"), "tagline": a.get("tagline"), "description": a.get("description"), "profile": a.get("profile")}
            for a in archetypes
        ]
        fig_options = [
            {"id": f.get("id"), "name": f.get("name"), "role": f.get("role"), "domain": f.get("domain"), "story": f.get("story"), "connection": f.get("connection"), "reflection": f.get("reflection")}
            for f in figures
        ]
        prompt_lines = [
            "You are selecting a symbolic archetype and a historical reflection lens for a Traitence assessment result.",
            f"Module: {module_name} ({module_code}).",
            "Rules:",
            "- Treat the archetype as a metaphor for the relative pattern in this attempt, not as a scientific type, fixed trait, diagnosis or ranking of intelligence.",
            "- Use ONLY the provided scores and answers. Do NOT invent scores, diagnoses, clinical facts or population comparisons.",
            "- Pick exactly one archetype_id from the archetype options and one historical_figure_id from the figure options.",
            "- Choose the archetype whose profile best matches the person's relative domain pattern and recorded answer outcomes in this attempt.",
            "- If domain scores are close, prefer the even-profile archetype and say the areas were closely matched rather than naming a standout.",
            "- Choose a historical figure whose domain/story is a useful reflective prompt for this pattern. Never claim the person is similar to, equivalent to or in the lineage of that figure.",
            "- Write personalized_connection: 2-3 sentences that name the relative pattern, offer one concrete reflection question, and include one concise caveat that this is symbolic only.",
            "- Do not mention IQ-style scores, percentiles, giftedness, superiority or future success. Do not say the figure's abilities are shared or inferred.",
            "- Return ONLY JSON: {\"archetype_id\": \"...\", \"historical_figure_id\": \"...\", \"personalized_connection\": \"...\"}",
            "",
            "Domain scores (0-100):",
            json.dumps(scores, ensure_ascii=False),
            "",
            "Calculation notes:",
            json.dumps(
                {
                    "domain_scores": "Weighted points earned divided by weighted points available in each domain.",
                    "problem_solving": "Weighted accuracy on moderate and hard cognitive items.",
                    "consistency": "Descriptive evenness of domain accuracy percentages.",
                    "memory_recall": "Combined recall score from three short exercises only.",
                },
                ensure_ascii=False,
            ),
            "",
            "Archetype options:",
            json.dumps(arch_options, ensure_ascii=False),
            "",
            "Historical figure options:",
            json.dumps(fig_options, ensure_ascii=False),
            "",
            "Raw answers (sample):",
        ]

        prompt_lines.extend(_answer_lines(questions, answers, limit=60))
        prompt_lines.append("")
        prompt_lines.append("Return JSON only.")
        parsed = _call_ollama("\n".join(prompt_lines))
        if isinstance(parsed, dict):
            aid = str(parsed.get("archetype_id") or "")
            hid = str(parsed.get("historical_figure_id") or "")
            by_a = {str(a.get("id")): a for a in archetypes}
            by_h = {str(f.get("id")): f for f in figures}
            if aid in by_a:
                chosen_arch = by_a[aid]
            if hid in by_h:
                chosen_fig = by_h[hid]
            if isinstance(parsed.get("personalized_connection"), str) and parsed.get("personalized_connection").strip():
                if chosen_fig:
                    chosen_fig = dict(chosen_fig)
                    chosen_fig["personalized_connection"] = parsed["personalized_connection"].strip()

    out: dict[str, Any] = {}
    if chosen_arch:
        out["archetype"] = {
            "id": chosen_arch.get("id"),
            "name": chosen_arch.get("name"),
            "tagline": chosen_arch.get("tagline"),
            "description": chosen_arch.get("description"),
            "image_path": chosen_arch.get("image_path"),
            "image_query": chosen_arch.get("image_query"),
            "theme": arch_data.get("theme"),

            "disclaimer": arch_data.get("disclaimer"),
            "profile": chosen_arch.get("profile") or {},
            "relative_note": _relative_pattern_note(scores),
        }

    if chosen_fig:
        out["historical_figure"] = {
            "id": chosen_fig.get("id"),
            "name": chosen_fig.get("name"),
            "gender": chosen_fig.get("gender"),
            "role": chosen_fig.get("role"),
            "domain": chosen_fig.get("domain"),
            "story": chosen_fig.get("story"),
            "connection": chosen_fig.get("personalized_connection")
            or f"{chosen_fig.get('connection') or ''} {_relative_pattern_note(scores)}".strip(),

            "reflection": chosen_fig.get("reflection"),
            "image_path": chosen_fig.get("image_path"),
            "source_url": chosen_fig.get("source_url"),
            "source_status": chosen_fig.get("source_status"),
            "disclaimer": hist_data.get("disclaimer"),
        }

    media_urls = build_media_urls(chosen_arch, chosen_fig) if fetch_media else {}
    if media_urls:
        if "archetype" in out:
            out["archetype"]["image_url"] = media_urls["archetype"].get("image_url")
        if "historical_figure" in out:
            out["historical_figure"]["image_url"] = media_urls["historical_figure"].get("image_url")
        out["media_urls"] = media_urls
    return out
