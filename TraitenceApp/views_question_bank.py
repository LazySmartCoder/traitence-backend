import json
import logging
import re
from pathlib import Path

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .llm import chat_completion_json, parse_json_object

logger = logging.getLogger(__name__)

MODULE_META = {
    "IQ": {"duration_minutes": 30, "title": "Intelligence & Cognitive Ability"},
}


def _load_bank(module_name: str):
    bank_dir = Path(settings.BASE_DIR) / "Question_Banks"
    key = module_name.strip().upper()
    file_path = bank_dir / f"{key}.json"
    if not file_path.exists():
        match = next((p for p in bank_dir.glob("*.json") if p.stem.upper() == key), None)
        if not match:
            return None, None
        file_path = match
    questions = json.loads(file_path.read_text(encoding="utf-8"))
    meta = MODULE_META.get(file_path.stem.upper(), {"duration_minutes": None, "title": file_path.stem})
    return file_path.stem.upper(), {"meta": meta, "questions": questions}


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?", text or "")


def _safe_rewrite(original: dict, rewritten: str) -> str:
    text = (rewritten or "").strip()
    if not text:
        return str(original.get("question") or "")
    # Never mutate explicit cross-question references.
    if re.search(r"shown before question\s+\d+", str(original.get("question") or ""), re.I):
        if re.search(r"shown before question\s+\d+", text, re.I) is None:
            return str(original.get("question") or "")
    # For fixed-answer/objective items, keep numeric content identical.
    if original.get("answer") not in (None, ""):
        if _numbers(str(original.get("question") or "")) != _numbers(text):
            return str(original.get("question") or "")
    return text


def _variant_prompt(module_code: str, title: str, items: list[dict]) -> str:
    payload = [
        {
            "number": q.get("number"),
            "question": q.get("question"),
            "type": q.get("type"),
            "options": q.get("options"),
            "answer": q.get("answer"),
            "domain": q.get("domain"),
        }
        for q in items
    ]
    return f"""
You rewrite assessment question wording for Traitence module {module_code} ({title}).
Return JSON only in this exact shape:
{{"questions":[{{"number":<number>,"question":"<rewritten text>"}}, ...]}}

Rules:
- Rewrite the "question" text for every provided item.
- Keep meaning, difficulty, tone, and what is being measured the same.
- Make small realistic changes: swap names, places, objects, roles, or use the same situation in a slightly different scenario.
- Keep options/answer/metadata unchanged (do not output them).
- If a question has a fixed correct answer or contains numbers/logic where changing details would make the answer wrong, keep the numbers/logic identical and only change safe wording (names/context). If no safe wording change is possible, return the original question text.
- Do not alter references like "shown before Question X".
- Keep each question self-contained and clear.
- Return one entry per provided number.

Items to rewrite:
{json.dumps(payload, ensure_ascii=False, indent=2)}
""".strip()


def _iq_variant_prompt(module_code: str, title: str, items: list[dict]) -> str:
    payload = []
    for q in items:
        item = {
            "number": q.get("number"),
            "question": q.get("question"),
            "type": q.get("type"),
            "options": q.get("options"),
            "answer": q.get("answer"),
            "domain": q.get("domain"),
            "difficulty": q.get("difficulty"),
        }
        if q.get("memorize_before"):
            item["memorize_before"] = q.get("memorize_before")
        payload.append(item)
    return f"""
You regenerate IQ assessment questions for Traitence module {module_code} ({title}).
Return JSON only in this exact shape:
{{"questions":[{{"number":<number>,"question":"...","options":[...],"answer":"...","memorize_before":{{"text":"...","display_seconds":<number>}} }}]}}

Rules:
- Regenerate the provided questions by changing values, figures, names, objects, or scenarios, but keep the exact situation/question intent the same.
- Keep question type, question variant/format, domain, difficulty, and number the same.
- Keep options count the same (or empty for memory recall/open items). You MAY and SHOULD change option values to match the regenerated question.
- Keep the answer logically correct for the regenerated question. The "answer" must exactly match one of the options for MCQ items.
- For memory_recall questions (no options): keep the same sequence type/length/format and update "answer" to the new sequence; keep the "shown before Question X" reference unchanged.
- For items that include memorize_before: regenerate memorize_before.text consistently with the paired recall answer/type, and keep display_seconds the same.
- Do NOT output or change weightage, estimated_seconds, scoring metadata beyond fields requested.
- No explanations, no markdown, no extra keys except memorize_before when present in input.

Items to regenerate:
{json.dumps(payload, ensure_ascii=False, indent=2)}
""".strip()


def _normalize_options(options: object) -> list[str] | None:
    if not isinstance(options, list):
        return None
    out = []
    for opt in options:
        if isinstance(opt, (str, int, float)):
            s = str(opt).strip()
            if s:
                out.append(s)
    return out


def _same_shape_options(orig: list, new: list) -> bool:
    if len(orig) != len(new):
        return False
    for o, n in zip(orig, new):
        if isinstance(o, (int, float)) and not re.fullmatch(r"-?\d+(?:\.\d+)?", str(n).strip()):
            # allow numeric-like strings but avoid obvious format drift
            pass
    return True


def _apply_iq_variant(original: dict, item: dict) -> dict:
    q = dict(original)
    text = item.get("question")
    if isinstance(text, str) and text.strip():
        # preserve explicit memory reference if model drops it
        orig_q = str(original.get("question") or "")
        m = re.search(r"shown before Question\s+\d+", orig_q, re.I)
        if m and m.group(0).lower() not in text.lower():
            text = orig_q
        q["question"] = text.strip()

    orig_opts = original.get("options") or []
    new_opts = _normalize_options(item.get("options"))
    if isinstance(orig_opts, list) and new_opts is not None and _same_shape_options(orig_opts, new_opts):
        if len(orig_opts) == 0 or len(new_opts) == len(orig_opts):
            q["options"] = new_opts

    ans = item.get("answer")
    if isinstance(ans, (str, int, float)):
        ans_s = str(ans).strip()
        opts = q.get("options") or []
        if opts:
            if ans_s in opts:
                q["answer"] = ans_s
            else:
                # try case-insensitive match
                match = next((o for o in opts if o.lower() == ans_s.lower()), None)
                if match:
                    q["answer"] = match
        else:
            # memory/open style
            if ans_s:
                q["answer"] = ans_s

    mb = original.get("memorize_before")
    mb_new = item.get("memorize_before")
    if isinstance(mb, dict) and isinstance(mb_new, dict):
        txt = mb_new.get("text")
        if isinstance(txt, (str, int, float)) and str(txt).strip():
            q["memorize_before"] = {**mb, "text": str(txt).strip(), "display_seconds": mb.get("display_seconds", mb_new.get("display_seconds"))}

    # keep memory recall answer/text aligned
    if q.get("domain") == "memory_recall" and isinstance(q.get("answer"), str):
        q["answer"] = q["answer"].strip()
    return q


def _sync_iq_memory_pairs(questions: list[dict]) -> list[dict]:
    by_num = {q.get("number"): dict(q) for q in questions if isinstance(q.get("number"), int)}
    for q in by_num.values():
        if q.get("domain") != "memory_recall":
            continue
        m = re.search(r"shown before Question\s+(\d+)", str(q.get("question") or ""), re.I)
        if not m:
            continue
        ref = int(m.group(1))
        stim = by_num.get(ref)
        stim_text = ((stim or {}).get("memorize_before") or {}).get("text") if isinstance((stim or {}).get("memorize_before"), dict) else None
        if isinstance(stim_text, (str, int, float)) and str(stim_text).strip():
            q["answer"] = str(stim_text).strip()
    return [by_num.get(q.get("number"), q) for q in questions]


def _apply_variants_once(questions: list[dict], module_code: str, title: str, limit: int | None = None) -> list[dict]:
    candidates = list(questions)
    if limit is not None:
        candidates = candidates[:limit]
    if not candidates:
        return questions
    is_iq = (module_code or "").upper() == "IQ"
    by_num: dict[int, dict] = {}
    chunk_size = 8 if is_iq else 10
    last_error: Exception | None = None
    for i in range(0, len(candidates), chunk_size):
        chunk = candidates[i:i + chunk_size]
        try:
            raw = chat_completion_json(
                messages=[
                    {"role": "system", "content": "You output valid JSON only."},
                    {"role": "user", "content": (_iq_variant_prompt(module_code, title, chunk) if is_iq else _variant_prompt(module_code, title, chunk))},
                ],
                timeout=120,
                max_tokens=3500 if is_iq else 2200,
                reasoning_effort="low",
            )
            rewrites = raw.get("questions") if isinstance(raw, dict) else None
            if not isinstance(rewrites, list):
                raise ValueError("Model returned invalid variant JSON.")
            originals = {q.get("number"): q for q in chunk}
            for item in rewrites:
                if not isinstance(item, dict):
                    continue
                num = item.get("number")
                orig = originals.get(num)
                if not isinstance(num, int) or not isinstance(orig, dict):
                    continue
                if is_iq:
                    by_num[num] = _apply_iq_variant(orig, item)
                else:
                    text = item.get("question")
                    if isinstance(text, str) and text.strip():
                        by_num[num] = {**orig, "question": _safe_rewrite(orig, text)}
        except Exception as e:
            last_error = e
            logger.exception("Question variant generation failed for %s chunk %s", module_code, i // chunk_size)
            continue
    if not by_num:
        if last_error:
            raise last_error
        return questions
    out = []
    for q in questions:
        num = q.get("number")
        if isinstance(num, int) and num in by_num:
            out.append(by_num[num])
        else:
            out.append(q)
    if is_iq:
        out = _sync_iq_memory_pairs(out)
    return out


def _apply_variants(questions: list[dict], module_code: str, title: str, limit: int | None = None) -> tuple[list[dict], int, str | None]:
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            out = _apply_variants_once(questions, module_code, title, limit=limit)
            variant_count = sum(1 for a, b in zip(questions, out) if a.get("question") != b.get("question") or a.get("options") != b.get("options") or a.get("answer") != b.get("answer") or a.get("memorize_before") != b.get("memorize_before"))
            if variant_count > 0:
                return out, variant_count, None
            last_error = ValueError("AI returned no question changes.")
        except Exception as e:
            last_error = e
            logger.exception("Question variant attempt %s failed for %s", attempt + 1, module_code)
    err = str(last_error) if last_error else "AI could not regenerate questions."
    return questions, 0, err


@api_view(["GET"])
@permission_classes([AllowAny])
def module_questions(request, module_name: str):
    loaded = _load_bank(module_name)
    if not loaded[0]:
        return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)
    module_code, data = loaded
    questions = data["questions"]
    meta = data["meta"]
    return Response(
        {
            "module": module_code,
            "title": meta["title"],
            "duration_minutes": meta["duration_minutes"],
            "total_questions": len(questions),
            "questions": questions,
        }
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def module_questions_variant(request, module_name: str):
    loaded = _load_bank(module_name)
    if not loaded[0]:
        return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)
    module_code, data = loaded
    questions = data["questions"]
    meta = data["meta"]
    variant_questions, variant_count, variant_error = _apply_variants(questions, module_code, meta["title"] or module_code, limit=None)
    return Response(
        {
            "module": module_code,
            "title": meta["title"],
            "duration_minutes": meta["duration_minutes"],
            "total_questions": len(variant_questions),
            "questions": variant_questions,
            "variant": variant_count > 0,
            "variant_count": variant_count,
            "variant_error": variant_error,
            "fallback_to_base": variant_count == 0,
        }
    )
