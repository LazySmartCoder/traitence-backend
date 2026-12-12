from __future__ import annotations

import json
import re

from .chat_context import (
    MAX_HISTORY_RECORDS,
    _iso,
    _latest_payload,
    _module_names,
    _module_records,
    build_catalog,
)
from .models import UserProfile
from .views_scoring import MODULE_REPORT_MODELS

VALID_TOOLS = {
    "list_completed_assessments",
    "get_assessment",
    "get_user_overview",
    "final",
}

_JSON_OBJECT_RE = re.compile(r"\{[^{}]*\}")
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")


def parse_tool_request(text: str) -> dict | None:
    """Extract a single known tool request from the model's text, if present."""
    if not text:
        return None
    cleaned = _FENCE_RE.sub("", text.strip()).strip()

    candidates = [cleaned]
    candidates.extend(_JSON_OBJECT_RE.findall(cleaned))
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        tool = payload.get("tool")
        if isinstance(tool, str) and tool.strip().lower() in VALID_TOOLS:
            payload["tool"] = tool.strip().lower()
            return payload
    return None


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


def _get_assessment(profile: UserProfile | None, args: dict) -> dict:
    code = str(args.get("module_code") or "").strip().upper()
    if code not in MODULE_REPORT_MODELS:
        names = _module_names()
        return {
            "error": "Unknown assessment.",
            "valid_assessments": [names.get(item, item) for item in MODULE_REPORT_MODELS],
        }

    records = _module_records(profile, code)
    if not records:
        return {
            "module_code": code,
            "module_name": _module_names().get(code, code),
            "completed": False,
            "message": "The user has not completed this assessment. Do not invent data.",
        }

    latest = _latest_payload(code, records[0])
    result = {
        "module_code": code,
        "module_name": latest.get("module_name"),
        "completed": True,
        "latest": latest,
    }
    if _as_bool(args.get("include_history")):
        previous = records[1 : 1 + MAX_HISTORY_RECORDS]
        result["history"] = [
            {
                "completed_at": _iso(record.completed_at or record.created_at),
                "overall_score": record.overall_score,
            }
            for record in reversed(previous)
        ]
    return result


def _user_overview(profile: UserProfile | None) -> dict:
    if profile is None:
        return {"error": "No profile is available for this user."}
    completed = [
        _module_names().get(item["module_code"], item["module_code"])
        for item in build_catalog(profile).get("completed_assessments", [])
    ]
    return {
        "name": profile.name or "",
        "username": profile.username or "",
        "subscribed": bool(profile.subscribed),
        "completed_assessments": completed,
    }


def execute_tool(name: str, args: dict, profile: UserProfile | None) -> dict:
    """Execute a read-only data tool scoped to the authenticated user's profile.

    The user is always supplied by the backend; tool arguments can never select a user.
    """
    tool = (name or "").strip().lower()
    arguments = args if isinstance(args, dict) else {}

    if tool == "list_completed_assessments":
        return build_catalog(profile)
    if tool == "get_assessment":
        return _get_assessment(profile, arguments)
    if tool == "get_user_overview":
        return _user_overview(profile)
    return {"error": f"Unknown tool: {tool}"}
