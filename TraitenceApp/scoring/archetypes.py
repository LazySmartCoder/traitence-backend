from __future__ import annotations

import json
import math
import zlib
from pathlib import Path
from typing import Any
from urllib import error, request

from django.conf import settings

from .wiki_images import build_media_urls


def _base_url() -> str:
    return getattr(settings, "OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def _model() -> str:
    return getattr(settings, "OLLAMA_MODEL", "gemma3:1b")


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
    return out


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
    payload = json.dumps({
        "model": _model(),
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2, "num_predict": 500},
    }).encode("utf-8")
    req = request.Request(
        f"{_base_url()}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            text = (body.get("response") or "").strip()
    except Exception:
        return None
    if not text:
        return None
    try:
        # strip fences
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:]
        s = cleaned.find("{"); e = cleaned.rfind("}")
        if s == -1 or e == -1: return None
        data = json.loads(cleaned[s:e+1])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def select_archetype_and_figure(
    module_code: str,
    module_name: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    result: dict[str, Any],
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
    if archetypes or figures:
        arch_options = [
            {"id": a.get("id"), "name": a.get("name"), "tagline": a.get("tagline"), "description": a.get("description"), "profile": a.get("profile")}
            for a in archetypes
        ]
        fig_options = [
            {"id": f.get("id"), "name": f.get("name"), "role": f.get("role"), "domain": f.get("domain"), "story": f.get("story"), "connection": f.get("connection"), "reflection": f.get("reflection")}
            for f in figures
        ]
        prompt_lines = [
            "You are selecting a symbolic archetype and a historical illustration for a Traitence assessment result.",
            f"Module: {module_name} ({module_code}).",
            "Rules:",
            "- Use ONLY the provided scores and answers. Do NOT diagnose, rank, or claim clinical facts.",
            "- Pick exactly one archetype_id from the archetype options and one historical_figure_id from the figure options.",
            "- Choose the archetype whose profile best matches the person's domain scores and answer patterns.",
            "- Choose a historical figure whose domain/story is a useful reflective lens for this person's pattern (not a claim they are similar).",
            "- Write a personalized_connection: 2-3 sentences, warm and specific, referencing the person's actual answer patterns/scores. Must include a clear disclaimer that this is a reflective lens, not evidence of similarity to the historical figure.",
            "- Return ONLY JSON: {\"archetype_id\": \"...\", \"historical_figure_id\": \"...\", \"personalized_connection\": \"...\"}",
            "",
            "Domain scores (0-100):",
            json.dumps(scores, ensure_ascii=False),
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
            "theme": arch_data.get("theme"),
            "disclaimer": arch_data.get("disclaimer"),
            "profile": chosen_arch.get("profile") or {},
        }
    if chosen_fig:
        out["historical_figure"] = {
            "id": chosen_fig.get("id"),
            "name": chosen_fig.get("name"),
            "gender": chosen_fig.get("gender"),
            "role": chosen_fig.get("role"),
            "domain": chosen_fig.get("domain"),
            "story": chosen_fig.get("story"),
            "connection": chosen_fig.get("personalized_connection") or chosen_fig.get("connection"),
            "reflection": chosen_fig.get("reflection"),
            "image_path": chosen_fig.get("image_path"),
            "source_url": chosen_fig.get("source_url"),
            "source_status": chosen_fig.get("source_status"),
            "disclaimer": hist_data.get("disclaimer"),
        }

    media_urls = build_media_urls(chosen_arch, chosen_fig)
    if media_urls:
        if "archetype" in out:
            out["archetype"]["image_url"] = media_urls["archetype"].get("image_url")
        if "historical_figure" in out:
            out["historical_figure"]["image_url"] = media_urls["historical_figure"].get("image_url")
        out["media_urls"] = media_urls
    return out
