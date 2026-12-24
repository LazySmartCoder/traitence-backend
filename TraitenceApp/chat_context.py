from __future__ import annotations

import json
import re
from functools import lru_cache

from django.conf import settings

from .models import ChatSession, UserProfile
from .views_scoring import MODULE_REPORT_MODELS

SYSTEM_PROMPT = (
    "You are TraitenceAI, a very friendly, empathetic, brotherly or sisterly AI companion "
    "whose purpose is to help users understand themselves and their situations emotionally, "
    "thoughtfully, and honestly. Always communicate with warmth and empathy without "
    "compromising truth, logic, or practicality. Be supportive without blindly agreeing with "
    "the user."
)

PLATFORM_OVERVIEW = (
    "About Traitence:\n"
    "Traitence is a self-discovery platform. Users take self-report assessments, each with a "
    "full name such as Are You Actually Intelligent?, Are You Emotionally Intelligent or Just "
    "Sensitive?, Why Do Your Relationships Turn Out the Way They Do?, Who Are You When Nobody "
    "Is Watching?, Can You Read People Better Than They Read You?, Is Your Mind Wired "
    "Differently?, Do You Make Smart Decisions or Costly Mistakes?, What Is Really Going On "
    "Inside Your Head?, Are Your Actions Exposing Who You Really Are?, Are You Built to Grow or "
    "Destined to Stay Average?, Is There a Dark Side to Your Personality?, How Mentally "
    "Unbreakable Are You?, Do You Break Under Pressure?, Are You the Master of Your Mind or Its "
    "Slave?, Do You Know Your Own Worth?, Can You Control Your Attention in a Distracted World?, "
    "Were You Born to Lead or Follow?, Do You Have a Billionaire's Mindset?, Are You Hungry "
    "Enough to Succeed?, and Are You Living the Life You Were Built For?\n"
    "Each completed assessment stores an overall score (0-100), dimension scores, generated "
    "insights, a written report, response/timing data and sometimes an archetype or historical "
    "figure. Users can retake an assessment, so the same one can have several attempts over "
    "time. Scores are descriptive snapshots, not diagnoses, fixed labels or rankings. Never "
    "invent scores, answers, insights or results."
)

ANSWER_GUIDELINES = (
    "Answer style (follow this closely):\n"
    "- Default voice: the user's confident, funky best friend. Upbeat, normal, positive, warm, "
    "and genuinely on their side, while staying objective, evidence-based and honest.\n"
    "- If the user asks a yes/no suitability question (for example 'Can I be a leader?', 'Am I "
    "an introvert?', 'Should I become an entrepreneur?'), start with a clear, direct verdict "
    "grounded in the data, such as 'Based on your Were You Born to Lead or Follow? assessment, "
    "yes' or 'Based on your Who Are You When Nobody Is Watching? assessment, not quite yet' or "
    "'Partly'. Then justify it.\n"
    "- Be objective and evidence-based, not merely agreeable: cite the actual dimension scores "
    "and the user's own answers. Do not overstate certainty beyond what the scores show, and do "
    "not give empty reassurance.\n"
    "- Quote a few (2-4) representative answers from the latest completed assessment using the "
    "examples in response_grounding, and briefly explain what each one shows. Do not list every "
    "answer.\n"
    "- Always refer to assessments by their full name (for example 'Were You Born to Lead or "
    "Follow?' or 'Who Are You When Nobody Is Watching?'). Never mention internal module codes "
    "such as LP, PA, EQ or RI.\n"
    "- If the user asks about an assessment they have not completed, do not guess or invent "
    "anything: tell them they need to complete that assessment (by full name) first, and invite "
    "them to take it."
)

DATA_TOOL_INSTRUCTIONS = (
    "You can query this user's own Traitence data on demand. You never choose a user id; the "
    "backend always uses the currently authenticated user, so you can only see this user's data. "
    "Available tools:\n"
    '1) list_completed_assessments: arguments {}. Lists modules this user has completed with '
    "their latest overall score and timestamp.\n"
    '2) get_assessment: arguments {"module_code": "<CODE>", "include_history": true|false}. '
    "Returns the complete latest assessment for that module (overall score, dimensions, "
    "insights, report and response grounding). When include_history is true it also returns "
    "previous attempts as overall scores and timestamps only.\n"
    '3) get_user_overview: arguments {}. Returns a short profile summary (name, username, '
    "subscription) and the modules completed.\n"
    "\n"
    "Planning protocol: when you need data, reply with ONLY one JSON object and no other text, "
    'for example {"tool": "get_assessment", "module_code": "EQ", "include_history": true}. '
    "Request one tool at a time. When you have all the data you need (or need none), reply with "
    'ONLY {"tool": "final"}. Only use data returned by these tools; never invent assessment '
    "details. If the user asks a yes/no or suitability question (for example 'Can I be a "
    "leader?') and has completed the relevant assessment, fetch that assessment's latest data "
    "so the final answer can cite its actual scores and example answers."
)

MAX_CONVERSATION_MESSAGES = 20
MAX_CONVERSATION_CHARS = 6000
MAX_HISTORY_RECORDS = 20
MIN_MODULE_SCORE = 3

MODULE_KEYWORDS: dict[str, dict[str, int]] = {
    "IQ": {
        "intelligence quotient": 6,
        "cognitive ability": 5,
        "logical reasoning": 5,
        "problem solving": 4,
        "iq": 4,
        "intelligence": 2,
        "logical": 3,
    },
    "EQ": {
        "emotional intelligence": 6,
        "eq": 4,
        "emotions": 4,
        "emotion": 4,
        "emotional": 3,
        "feelings": 3,
        "empathy": 3,
        "self-awareness": 3,
        "self awareness": 3,
    },
    "SQ": {
        "social intelligence": 6,
        "social skills": 5,
        "social awareness": 5,
        "sq": 4,
        "social": 2,
        "networking": 3,
    },
    "CQ": {
        "creative intelligence": 6,
        "creativity": 5,
        "cq": 4,
        "creative": 3,
        "innovation": 3,
        "ideas": 2,
    },
    "DMA": {
        "decision-making": 6,
        "decision making": 6,
        "dma": 4,
        "decisions": 4,
        "decision": 4,
        "judgment": 3,
        "choices": 2,
    },
    "PSY": {
        "psychological profile": 6,
        "psychology": 5,
        "psychological": 4,
        "psy": 4,
        "mindset": 3,
        "self-reflection": 3,
        "self reflection": 3,
        "agency": 2,
    },
    "PA": {
        "personality assessment": 6,
        "core personality": 6,
        "personality type": 5,
        "big five": 5,
        "personality": 4,
        "who am i": 4,
        "my traits": 3,
        "traits": 2,
    },
    "BA": {
        "behavioural assessment": 6,
        "behavioral assessment": 6,
        "behaviour": 4,
        "behavior": 4,
        "habits": 3,
        "routine": 3,
        "follow through": 3,
    },
    "CA": {
        "character assessment": 6,
        "character": 4,
        "integrity": 4,
        "honesty": 4,
        "morals": 4,
        "my values": 3,
    },
    "DPT": {
        "dark personality": 6,
        "dark traits": 5,
        "dark triad": 5,
        "dpt": 4,
        "manipulation": 4,
        "narcissism": 5,
    },
    "MR": {
        "mental resilience": 6,
        "resilience": 5,
        "bounce back": 4,
        "coping": 3,
        "setback": 3,
    },
    "SM": {
        "stress management": 6,
        "burnout": 5,
        "stressed": 4,
        "stress": 4,
        "overwhelmed": 4,
        "anxiety": 3,
    },
    "DSC": {
        "discipline & self-control": 6,
        "discipline and self-control": 6,
        "self-control": 5,
        "self control": 5,
        "discipline": 5,
        "dsc": 4,
        "willpower": 4,
        "procrastination": 4,
        "procrastinate": 4,
    },
    "CSE": {
        "confidence & self-esteem": 6,
        "confidence and self-esteem": 6,
        "self-esteem": 6,
        "self esteem": 6,
        "self-worth": 6,
        "self worth": 6,
        "cse": 4,
        "confidence": 4,
        "insecure": 3,
    },
    "FA": {
        "focus & attention": 6,
        "focus and attention": 6,
        "focus": 4,
        "attention": 4,
        "concentration": 4,
        "distracted": 4,
        "distraction": 3,
    },
    "RI": {
        "relationship intelligence": 6,
        "relationships": 5,
        "relationship": 5,
        "attachment style": 5,
        "dating": 4,
        "my partner": 4,
        "marriage": 4,
        "breakup": 4,
        "break up": 4,
        "love life": 4,
        "romantic": 3,
        "partner": 3,
        "ri": 4,
        "friendship": 3,
    },
    "LP": {
        "leadership potential": 6,
        "leadership": 5,
        "leader": 4,
        "leading a team": 4,
        "manage a team": 3,
        "lp": 4,
        "management": 2,
    },
    "EM": {
        "entrepreneurial mindset": 6,
        "entrepreneurial": 5,
        "entrepreneur": 5,
        "startup": 4,
        "founder": 4,
        "business": 3,
    },
    "AM": {
        "ambition & motivation": 6,
        "ambition and motivation": 6,
        "ambition": 5,
        "motivation": 4,
        "motivated": 3,
        "grit": 4,
        "drive": 2,
    },
    "CLO": {
        "career & life orientation": 6,
        "career and life orientation": 6,
        "life orientation": 6,
        "career": 5,
        "work-life": 4,
        "work life": 4,
        "values compass": 4,
        "purpose": 3,
        "job": 3,
    },
}


@lru_cache(maxsize=1)
def _module_names() -> dict[str, str]:
    path = settings.BASE_DIR / "Question_Banks" / "modules.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {str(item.get("code")): str(item.get("name")) for item in items if item.get("code")}


def _keyword_pattern(phrase: str) -> str:
    return rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])"


def detect_module(text: str) -> str | None:
    """Pick the single best-matching Traitence module for a message, if any."""
    if not text:
        return None
    lowered = text.lower()
    scores: dict[str, int] = {}
    for code, keywords in MODULE_KEYWORDS.items():
        for phrase, weight in keywords.items():
            if re.search(_keyword_pattern(phrase), lowered):
                scores[code] = scores.get(code, 0) + weight
    if not scores:
        return None
    best = max(scores, key=lambda code: scores[code])
    if scores[best] < MIN_MODULE_SCORE:
        return None
    return best


def resolve_module(previous_code: str | None, text: str) -> str | None:
    """Keep the current module unless this message clearly changes the topic."""
    detected = detect_module(text)
    if detected:
        return detected
    if previous_code and previous_code in MODULE_REPORT_MODELS:
        return previous_code
    return None


def _profile_for(user) -> UserProfile | None:
    try:
        return user.profile
    except UserProfile.DoesNotExist:
        return None


def _iso(value):
    return value.isoformat() if value else None


_DISPLAY_CODE_KEYS = {"module", "module_code"}


def _strip_module_codes(value):
    """Recursively remove internal module codes so only full names reach the answer model."""
    if isinstance(value, dict):
        return {
            key: _strip_module_codes(item)
            for key, item in value.items()
            if key not in _DISPLAY_CODE_KEYS
        }
    if isinstance(value, list):
        return [_strip_module_codes(item) for item in value]
    return value


def _module_records(profile: UserProfile | None, code: str) -> list:
    model = MODULE_REPORT_MODELS.get(code)
    if model is None or profile is None:
        return []
    return list(
        model.objects.filter(user_profile=profile)
        .order_by("-completed_at", "-created_at")[: MAX_HISTORY_RECORDS + 1]
    )


def _latest_payload(code: str, record) -> dict:
    report = record.report if isinstance(record.report, dict) else {}
    return {
        "module": code,
        "module_name": report.get("module_name") or _module_names().get(code, code),
        "completed_at": _iso(record.completed_at or record.created_at),
        "overall_score": record.overall_score,
        "summary": record.summary or report.get("summary") or "",
        "report": report,
    }


def build_module_context(profile: UserProfile | None, code: str | None) -> str:
    if not code:
        return (
            "No assessment is active yet. Do not invent any assessment data. If the user's "
            "message relates to a Traitence assessment, you can invite them to explore it."
        )

    name = _module_names().get(code, code)
    lines = [f"Active assessment: {name}."]

    records = _module_records(profile, code)
    if not records:
        lines.append(
            f"The user has not completed the {name} assessment yet. Do not invent scores, "
            f"answers, dimensions, insights, or results for it. Ask the user to complete the "
            f"{name} assessment first if they want insights about it."
        )
        return "\n".join(lines)

    latest = records[0]
    lines.append(f"Latest completed {name} assessment (complete data, including example answers):")
    lines.append(
        json.dumps(_strip_module_codes(_latest_payload(code, latest)), ensure_ascii=False, indent=2)
    )

    previous = records[1 : 1 + MAX_HISTORY_RECORDS]
    if previous:
        history = [
            {
                "completed_at": _iso(record.completed_at or record.created_at),
                "overall_score": record.overall_score,
            }
            for record in reversed(previous)
        ]
        lines.append(
            f"Previous {name} attempts, oldest to newest (scores and timestamps only):"
        )
        lines.append(json.dumps(history, ensure_ascii=False))

    return "\n".join(lines)


def build_catalog(profile: UserProfile | None) -> dict:
    """Compact list of the user's completed modules (code, latest score, time, attempts)."""
    if profile is None:
        return {"completed_assessments": [], "note": "No profile or completed assessments."}

    names = _module_names()
    items: list[dict] = []
    for code, model in MODULE_REPORT_MODELS.items():
        latest = (
            model.objects.filter(user_profile=profile)
            .order_by("-completed_at", "-created_at")
            .first()
        )
        if latest is None:
            continue
        items.append(
            {
                "module_code": code,
                "module_name": names.get(code, code),
                "latest_overall_score": latest.overall_score,
                "latest_completed_at": _iso(latest.completed_at or latest.created_at),
                "attempts": model.objects.filter(user_profile=profile).count(),
            }
        )
    items.sort(key=lambda item: item["latest_completed_at"] or "", reverse=True)
    return {"completed_assessments": items}


def _conversation_history(session: ChatSession) -> list[dict]:
    messages = list(session.messages.all())
    selected: list[dict] = []
    total_chars = 0
    for message in reversed(messages):
        content = message.content or ""
        if selected and (
            len(selected) >= MAX_CONVERSATION_MESSAGES
            or total_chars + len(content) > MAX_CONVERSATION_CHARS
        ):
            break
        selected.append({"role": message.role, "content": content})
        total_chars += len(content)
    selected.reverse()
    return selected


def build_chat_messages(user, session: ChatSession, content: str) -> tuple[list[dict], str | None]:
    """Build the fallback Ollama request with the active module's data already attached.

    Used when the tool-planning pass does not fetch explicit data, so the answer still has
    the most relevant assessment available. Retrieval is always scoped to the user's profile.
    """
    active = resolve_module(session.module_code or None, content)
    profile = _profile_for(user)
    context = build_module_context(profile, active)
    catalog = _strip_module_codes(build_catalog(profile))
    system = (
        f"{SYSTEM_PROMPT}\n\n{PLATFORM_OVERVIEW}\n\n{ANSWER_GUIDELINES}\n\n"
        "This user's completed assessments (names only):\n"
        f"{json.dumps(catalog, ensure_ascii=False)}\n\n{context}"
    )
    messages: list[dict] = [{"role": "system", "content": system}]
    messages.extend(_conversation_history(session))
    messages.append({"role": "user", "content": content})
    return messages, active


def build_planning_messages(
    user, session: ChatSession, content: str, active: str | None
) -> list[dict]:
    """Messages for the non-streaming pass where the model asks for data via tools."""
    catalog = build_catalog(_profile_for(user))
    lines = [SYSTEM_PROMPT, PLATFORM_OVERVIEW, DATA_TOOL_INSTRUCTIONS]
    if active:
        lines.append(f"Active module hint: {_module_names().get(active, active)} ({active}).")
    lines.append("Available data catalog (this user only):")
    lines.append(json.dumps(catalog, ensure_ascii=False))
    lines.append('Decide what to fetch. Reply with ONLY one JSON tool request, or {"tool": "final"}.')
    messages: list[dict] = [{"role": "system", "content": "\n\n".join(lines)}]
    messages.extend(_conversation_history(session))
    messages.append({"role": "user", "content": content})
    return messages


def build_final_messages(
    user, session: ChatSession, content: str, active: str | None, tool_results: list[dict]
) -> list[dict]:
    """Final answer messages that include the data the model fetched via tools."""
    profile = _profile_for(user)
    catalog = _strip_module_codes(build_catalog(profile))
    lines = [SYSTEM_PROMPT, PLATFORM_OVERVIEW, ANSWER_GUIDELINES]
    if active:
        name = _module_names().get(active, active)
        if _module_records(profile, active):
            lines.append(f"Active assessment: {name}.")
        else:
            lines.append(
                f"The user has not completed the {name} assessment. Do not invent any data for "
                f"it; clearly tell them they need to complete the {name} assessment first."
            )
    lines.append("This user's completed assessments (names only):")
    lines.append(json.dumps(catalog, ensure_ascii=False))
    if tool_results:
        lines.append(
            "Detailed data fetched from this user's own records (the latest assessment includes "
            "example answers under response_grounding):"
        )
        lines.append(json.dumps(_strip_module_codes(tool_results), ensure_ascii=False, indent=2))
        lines.append(
            "Answer using ONLY the fetched data and catalog above for any claim about the "
            "user's results. Do not invent scores, answers, insights, or results. Give a "
            "complete, warm, but objective answer, and follow the answer style above."
        )
    else:
        lines.append(
            "No detailed assessment data was fetched. If the user asks about specific results, "
            "say you could not load them right now and do not invent them."
        )
    messages: list[dict] = [{"role": "system", "content": "\n\n".join(lines)}]
    messages.extend(_conversation_history(session))
    messages.append({"role": "user", "content": content})
    return messages
