from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Purchase, UserProfile, UserScores
from .scoring.iq import compute_iq_scores
from .scoring.generic import compute_generic_scores
from .scoring.explanations import generate_question_explanations

User = get_user_model()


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
    completed_at = timezone.now()
    record = None
    if user:
        record = UserScores.objects.create(
            user=user, module_id=module_id, module_name=module_name,
            answers=merged_answers,
            response_times={str(k): v for k, v in response_times.items()},
            memory_responses={str(k): v for k, v in memory_responses.items()},
            scores=result,
            overall_score=result.get("overall", {}).get("weighted_cognitive_score"),
            completed_at=completed_at,
        )
    return Response({"success": True, "module_id": module_id, "module_name": module_name, "user_email": email or None, "score_id": record.id if record else None, "result": result}, status=status.HTTP_201_CREATED)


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

    result = compute_generic_scores(questions, {str(k): v for k, v in answers.items()}, {str(k): v for k, v in response_times.items()})
    module_id = str(data.get("module_id") or module_name.upper())
    module_title = str(data.get("module_name") or module_name.upper())
    record = UserScores.objects.create(
        user=user, module_id=module_id, module_name=module_title,
        answers={str(k): v for k, v in answers.items()},
        response_times={str(k): v for k, v in response_times.items()},
        memory_responses={},
        scores=result,
        overall_score=(result.get("overall") or {}).get("score"),
        completed_at=timezone.now(),
    )
    return Response({"success": True, "module_id": module_id, "module_name": module_title, "user_email": email, "score_id": record.id, "result": result}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def get_iq_result(request, score_id: int):
    try:
        record = UserScores.objects.select_related("user").get(
            id=score_id,
            user__email__iexact=(request.query_params.get("email") or "").strip(),
        )
    except UserScores.DoesNotExist:
        return Response({"detail": "Result not found."}, status=status.HTTP_404_NOT_FOUND)
    if record.module_id.upper() != "IQ":
        return Response({"detail": "Result not found."}, status=status.HTTP_404_NOT_FOUND)
    if not Purchase.objects.filter(score=record, status=Purchase.Status.PAID).exists():
        return Response({"detail": "Purchase required to access this result."}, status=status.HTTP_402_PAYMENT_REQUIRED)
    return Response({"score_id": record.id, "module_id": record.module_id, "module_name": record.module_name, "user_email": record.user.email, "overall_score": record.overall_score, "completed_at": record.completed_at, "result": record.scores})


@api_view(["GET"])
@permission_classes([AllowAny])
def list_user_scores(request):
    email = (request.query_params.get("email") or "").strip().lower()
    if not email:
        return Response({"detail": "email is required."}, status=status.HTTP_400_BAD_REQUEST)
    qs = UserScores.objects.filter(user__email=email).order_by("-created_at")
    return Response([{"score_id": r.id, "module_id": r.module_id, "module_name": r.module_name, "overall_score": r.overall_score, "completed_at": r.completed_at} for r in qs[:50]])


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
        for field in ("name", "mobile", "avatar"):
            if field in data:
                setattr(profile, field, str(data.get(field) or ""))
        if "subscribed" in data:
            profile.subscribed = bool(data.get("subscribed"))
        profile.email = email
        profile.save()
    return Response({"username": user.username, "name": profile.name, "email": profile.email or user.email, "mobile": profile.mobile, "avatar": profile.avatar, "subscribed": profile.subscribed})
