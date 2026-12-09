from __future__ import annotations

import json
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import (
    AMReport,
    BAReport,
    CAReport,
    CLOReport,
    CQReport,
    CSEReport,
    DMAReport,
    DPTReport,
    DSCReport,
    EMReport,
    EQReport,
    FAReport,
    LPReport,
    MRReport,
    PAReport,
    PSYReport,
    RIReport,
    SMReport,
    SQReport,
    UserProfile,
)
from .scoring.iq import compute_iq_scores
from .scoring.generic import compute_generic_scores
from .scoring.explanations import generate_question_explanations
from .scoring.reports import generate_module_report
from .scoring.archetypes import select_archetype_and_figure

User = get_user_model()

MODULE_REPORT_MODELS = {
    "AM": AMReport,
    "BA": BAReport,
    "CA": CAReport,
    "CLO": CLOReport,
    "CQ": CQReport,
    "CSE": CSEReport,
    "DMA": DMAReport,
    "DPT": DPTReport,
    "DSC": DSCReport,
    "EM": EMReport,
    "EQ": EQReport,
    "FA": FAReport,
    "LP": LPReport,
    "MR": MRReport,
    "PA": PAReport,
    "PSY": PSYReport,
    "RI": RIReport,
    "SM": SMReport,
    "SQ": SQReport,
}


def _load_bank(module: str) -> list[dict]:
    bank_dir = Path(settings.BASE_DIR) / "Question_Banks"
    key = module.strip().upper()
    file_path = bank_dir / f"{key}.json"
    if not file_path.exists():
        match = next((p for p in bank_dir.glob("*.json") if p.stem.upper() == key), None)
        if not match:
            return []
        file_path = match
    return json.loads(file_path.read_text(encoding="utf-8"))


def _load_iq_bank() -> list[dict]:
    return _load_bank("IQ")


def _get_or_create_email_user(email: str):
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        return None, "A valid email is required."
    username = email
    user, created = User.objects.get_or_create(
        username=username,
        defaults={"email": email},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    else:
        if user.email != email:
            user.email = email
            user.save(update_fields=["email"])
    profile, _ = UserProfile.objects.get_or_create(user=user, defaults={"email": email, "name": email.split("@")[0]})
    if profile.email != email:
        profile.email = email
        profile.save(update_fields=["email"])
    return user, None


@api_view(["POST"])
@permission_classes([AllowAny])
def submit_iq_assessment(request):
    data = request.data if hasattr(request, "data") else {}
    email = (data.get("email") or "").strip().lower()
    user = None
    if email:
        user, err = _get_or_create_email_user(email)
        if err:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)

    answers = data.get("answers") or {}
    response_times = data.get("response_times") or {}
    memory_responses = data.get("memory_responses") or {}
    if not isinstance(answers, dict) or not isinstance(response_times, dict) or not isinstance(memory_responses, dict):
        return Response({"detail": "answers, response_times and memory_responses must be objects."}, status=status.HTTP_400_BAD_REQUEST)

    merged_answers = {str(k): v for k, v in answers.items()}
    for k, v in memory_responses.items():
        merged_answers[str(k)] = v

    questions = _load_iq_bank()
    result = compute_iq_scores(questions, merged_answers, response_times)
    explanations = generate_question_explanations(result.get("per_question", []))
    for item in result.get("per_question", []):
        item["explanation"] = explanations.get(str(item.get("number")), "")

    module_id = str(data.get("module_id") or "IQ")
    module_name = str(data.get("module_name") or "Intelligence & Cognitive Ability")
    return Response({"success": True, "module_id": module_id, "module_name": module_name, "user_email": email or None, "score_id": None, "result": result}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def submit_module_assessment(request, module_name: str):
    data = request.data if hasattr(request, "data") else {}
    email = (data.get("email") or "").strip().lower()
    user, err = _get_or_create_email_user(email)
    if err:
        return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)

    answers = data.get("answers") or {}
    response_times = data.get("response_times") or {}
    if not isinstance(answers, dict) or not isinstance(response_times, dict):
        return Response({"detail": "answers and response_times must be objects."}, status=status.HTTP_400_BAD_REQUEST)

    questions = _load_bank(module_name)
    if not questions:
        return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)

    clean_answers = {str(k): v for k, v in answers.items()}
    clean_times = {str(k): v for k, v in response_times.items()}
    result = compute_generic_scores(questions, clean_answers, clean_times)
    module_id = str(data.get("module_id") or module_name.upper())
    module_title = str(data.get("module_name") or module_name.upper())
    completed_at = timezone.now()

    report_payload = None
    report_record = None
    archetype_payload = {}
    report_model = MODULE_REPORT_MODELS.get(module_id.upper())
    if report_model is not None:
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"email": email, "name": email.split("@")[0]}
        )
        try:
            report_payload = generate_module_report(
                module_id.upper(), module_title, questions, clean_answers, clean_times, result
            )
        except Exception:
            report_payload = {
                "module": module_id.upper(),
                "module_name": module_title,
                "summary": "",
                "dimensions": [],
                "insights": [],
                "timing": {},
                "parameters": [],
                "insights_definition": [],
                "model": "template-fallback",
            }
        try:
            archetype_payload = select_archetype_and_figure(
                module_id.upper(), module_title, questions, clean_answers, result
            )
        except Exception:
            archetype_payload = {}
        if archetype_payload:
            report_payload["archetype"] = archetype_payload.get("archetype")
            report_payload["historical_figure"] = archetype_payload.get("historical_figure")
            report_payload["media_urls"] = archetype_payload.get("media_urls") or {}
        field_names = {field.name for field in report_model._meta.concrete_fields}
        domain_kwargs = {}
        for domain, domain_data in (result.get("domains") or {}).items():
            if domain not in field_names:
                continue
            try:
                domain_kwargs[domain] = float((domain_data or {}).get("score") or 0)
            except (TypeError, ValueError):
                continue
        report_record = report_model.objects.create(
            user_profile=profile,
            parameters=report_payload.get("parameters") or [],
            insights=report_payload.get("insights_definition") or [],
            summary=report_payload.get("summary") or "",
            report=report_payload,
            timing=report_payload.get("timing") or {},
            model_used=report_payload.get("model") or "",
            archetype=archetype_payload.get("archetype") or {},
            historical_figure=archetype_payload.get("historical_figure") or {},
            media_urls=archetype_payload.get("media_urls") or {},
            overall_score=(result.get("overall") or {}).get("score"),
            completed_at=completed_at,
            **domain_kwargs,
        )

    return Response({
        "success": True,
        "module_id": module_id,
        "module_name": module_title,
        "user_email": email,
        "score_id": None,
        "result": result,
        "report_id": report_record.id if report_record else None,
        "report": report_payload,
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def module_report_history(request, module_name: str):
    email = (request.query_params.get("email") or "").strip().lower()
    if not email:
        return Response({"detail": "email is required."}, status=status.HTTP_400_BAD_REQUEST)
    code = (module_name or "").strip().upper()
    model = MODULE_REPORT_MODELS.get(code)
    if model is None:
        return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)

    base_fields = {
        "id",
        "user_profile",
        "parameters",
        "insights",
        "summary",
        "report",
        "timing",
        "model_used",
        "overall_score",
        "completed_at",
        "created_at",
        "updated_at",
    }
    domain_fields = [
        field.name
        for field in model._meta.concrete_fields
        if field.name not in base_fields and isinstance(field, models.FloatField)
    ]
    records = list(
        model.objects.filter(user_profile__email__iexact=email)
        .order_by("-completed_at", "-created_at")[:20]
    )
    records.reverse()
    history = []
    for record in records:
        domains = {}
        for name in domain_fields:
            value = getattr(record, name, None)
            if value is not None:
                domains[name] = value
        history.append(
            {
                "report_id": record.id,
                "completed_at": record.completed_at,
                "overall_score": record.overall_score,
                "domains": domains,
            }
        )
    return Response({"module_id": code, "history": history})


USERNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{1,28}[a-z0-9])$")
RESERVED_USERNAMES = {
    "api",
    "admin",
    "assessments",
    "courses",
    "intelligence-cognitive",
    "login",
    "profile",
    "u",
    "you",
}


def _clean_username(value: object) -> tuple[str | None, str | None]:
    raw = value.strip().lower() if isinstance(value, str) else ""
    if not raw:
        return None, None
    if not USERNAME_RE.match(raw):
        return (
            None,
            "Username must be 3-30 characters using lowercase letters, numbers, hyphens or underscores, and start and end with a letter or number.",
        )
    if raw in RESERVED_USERNAMES:
        return None, "That username is not available."
    return raw, None


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def profile_view(request):
    email = (request.query_params.get("email") or (request.data.get("email") if hasattr(request, "data") else "") or "").strip().lower()
    if not email or "@" not in email:
        return Response({"detail": "A valid email is required."}, status=status.HTTP_400_BAD_REQUEST)
    user, err = _get_or_create_email_user(email)
    if err:
        return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
    profile = user.profile
    if request.method == "POST":
        data = request.data
        if "username" in data:
            username, error = _clean_username(data.get("username"))
            if error:
                return Response({"detail": error}, status=status.HTTP_400_BAD_REQUEST)
            if (
                username
                and UserProfile.objects.filter(username__iexact=username)
                .exclude(pk=profile.pk)
                .exists()
            ):
                return Response({"detail": "That username is already taken."}, status=status.HTTP_400_BAD_REQUEST)
            profile.username = username
        for field in ("name", "mobile", "avatar"):
            if field in data:
                setattr(profile, field, str(data.get(field) or ""))
        if "subscribed" in data:
            profile.subscribed = bool(data.get("subscribed"))
        profile.email = email
        profile.save()
    return Response(
        {
            "username": profile.username,
            "name": profile.name,
            "email": profile.email or user.email,
            "mobile": profile.mobile,
            "avatar": profile.avatar,
            "subscribed": profile.subscribed,
        }
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def public_profile(request, username: str):
    profile = (
        UserProfile.objects.select_related("user")
        .filter(username__iexact=(username or "").strip())
        .first()
    )
    if profile is None:
        return Response({"detail": "Profile not found."}, status=status.HTTP_404_NOT_FOUND)

    completed = []
    for code, model in MODULE_REPORT_MODELS.items():
        record = (
            model.objects.filter(user_profile=profile)
            .order_by("-completed_at", "-created_at")
            .first()
        )
        if record is None:
            continue
        report = record.report or {}
        completed.append(
            {
                "module_id": code,
                "module_name": report.get("module_name") or code,
                "overall_score": record.overall_score,
                "completed_at": record.completed_at,
                "report_id": record.id,
                "summary": record.summary or report.get("summary") or "",
            }
        )

    completed.sort(
        key=lambda item: item["completed_at"].timestamp() if item["completed_at"] else 0.0,
        reverse=True,
    )

    return Response(
        {
            "username": profile.username,
            "name": profile.name or profile.username or "Traitence member",
            "avatar": profile.avatar,
            "completed": completed,
        }
    )
