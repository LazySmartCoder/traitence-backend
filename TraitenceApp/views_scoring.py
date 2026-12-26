from __future__ import annotations

import json
import re
from pathlib import Path

import requests

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models import F
from django.http import HttpResponse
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
    IQReport,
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
from .scoring.explanations import generate_preference_insights, generate_question_explanations
from .scoring.reports import (
    build_iq_interpretation,
    generate_iq_report,
    generate_module_report,
    generate_short_description,
    load_module_definition,
)
from .scoring.archetypes import select_archetype_and_figure

from .auth_views import get_authenticated_user
from .report_email import send_report_ready_email
from .report_pdf import build_report_pdf
from .certificate_pdf import build_certificate_pdf, verify_url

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
    "IQ": IQReport,
    "LP": LPReport,
    "MR": MRReport,
    "PA": PAReport,
    "PSY": PSYReport,
    "RI": RIReport,
    "SM": SMReport,
    "SQ": SQReport,
}


def _highest_scoring_figure_image(profile: UserProfile) -> str | None:
    best_score: float | None = None
    best_completed = None
    best_url: str | None = None
    for model in set(MODULE_REPORT_MODELS.values()):
        records = (
            model.objects.filter(user_profile=profile, overall_score__isnull=False)
            .order_by("-overall_score", "completed_at")
            .values("overall_score", "completed_at", "historical_figure", "media_urls")[:5]
        )
        for record in records:
            figure = record.get("historical_figure") or {}
            url = figure.get("image_url")
            if not url:
                media = record.get("media_urls") or {}
                url = (media.get("historical_figure") or {}).get("image_url")
            if not url:
                continue
            try:
                score = float(record.get("overall_score"))
            except (TypeError, ValueError):
                continue
            completed = record.get("completed_at")
            if (
                best_score is None
                or score > best_score
                or (score == best_score and completed and best_completed and completed < best_completed)
            ):
                best_score = score
                best_completed = completed
                best_url = url
            break
    return best_url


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


def _normalize_options(options: object) -> list | None:
    if not isinstance(options, list):
        return None
    out = []
    for opt in options:
        if isinstance(opt, (str, int, float)):
            s = str(opt).strip()
            if s:
                out.append(s)
    return out


def _apply_question_overrides(questions: list[dict], overrides: object) -> list[dict]:
    if not isinstance(overrides, list):
        return questions
    by_num: dict[int, dict] = {}
    for item in overrides:
        if not isinstance(item, dict):
            continue
        num = item.get("number")
        if isinstance(num, int):
            by_num[num] = item
    if not by_num:
        return questions
    out = []
    for q in questions:
        num = q.get("number")
        ov = by_num.get(num) if isinstance(num, int) else None
        if not ov:
            out.append(q)
            continue
        nq = dict(q)
        text = ov.get("question")
        if isinstance(text, str) and text.strip():
            nq["question"] = text.strip()
        opts = _normalize_options(ov.get("options"))
        if opts is not None and isinstance(q.get("options"), list) and len(opts) == len(q.get("options") or []):
            nq["options"] = opts
        ans = ov.get("answer")
        if isinstance(ans, (str, int, float)) and str(ans).strip():
            ans_s = str(ans).strip()
            opts_now = nq.get("options") or []
            if not opts_now or ans_s in opts_now:
                nq["answer"] = ans_s
            else:
                match = next((o for o in opts_now if str(o).lower() == ans_s.lower()), None)
                if match:
                    nq["answer"] = match
        mb = ov.get("memorize_before")
        if isinstance(mb, dict) and isinstance(q.get("memorize_before"), dict):
            txt = mb.get("text")
            if isinstance(txt, (str, int, float)) and str(txt).strip():
                nq["memorize_before"] = {**(q.get("memorize_before") or {}), "text": str(txt).strip()}
        out.append(nq)
    return out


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


def _profile_payload(profile: UserProfile) -> dict:
    return {
        "username": profile.username,
        "name": profile.name,
        "email": profile.email or profile.user.email,
        "mobile": profile.mobile,
        "avatar": profile.avatar,
        "subscribed": profile.subscribed,
        "show_public_details": profile.show_public_details,
    }


@api_view(["POST"])
@permission_classes([AllowAny])
def submit_iq_assessment(request):
    data = request.data if hasattr(request, "data") else {}
    email = (data.get("email") or "").strip().lower()
    user = get_authenticated_user(request)
    profile = None
    if user is not None:
        email = ((user.email or email) or "").strip().lower()
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"email": email, "name": (email or "").split("@")[0]}
        )
        if email and (profile.email or "").lower() != email:
            profile.email = email
            profile.save(update_fields=["email"])
    elif email:
        user, err = _get_or_create_email_user(email)
        if err:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"email": email, "name": email.split("@")[0]}
        )

    answers = data.get("answers") or {}
    response_times = data.get("response_times") or {}
    memory_responses = data.get("memory_responses") or {}
    if not isinstance(answers, dict) or not isinstance(response_times, dict) or not isinstance(memory_responses, dict):
        return Response({"detail": "answers, response_times and memory_responses must be objects."}, status=status.HTTP_400_BAD_REQUEST)

    merged_answers = {str(k): v for k, v in answers.items()}
    for k, v in memory_responses.items():
        merged_answers[str(k)] = v

    questions = _apply_question_overrides(_load_iq_bank(), data.get("questions"))
    result = compute_iq_scores(questions, merged_answers, response_times)
    module_id = str(data.get("module_id") or "IQ").upper()
    module_name = str(data.get("module_name") or "Are You Actually Intelligent?")
    try:
        explanations = generate_question_explanations(
            result.get("per_question", []), module_id, module_name
        )
    except Exception:
        explanations = {}
    for item in result.get("per_question", []):
        item["explanation"] = explanations.get(str(item.get("number")), "") or ""

    domains = result.get("domains") or {}
    dimensions = [
        {"label": (value or {}).get("label") or key.replace("_", " ").title(), "score": (value or {}).get("score") or 0}
        for key, value in domains.items()
    ]
    dimensions.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    try:
        overall_score = float((result.get("overall") or {}).get("weighted_cognitive_score") or 0)
    except (TypeError, ValueError):
        overall_score = 0.0
    try:
        traitence_iq = float((result.get("traitence_iq") or {}).get("score"))
    except (TypeError, ValueError):
        traitence_iq = None
    strongest = dimensions[0]["label"] if dimensions else "your cognitive profile"
    growth = dimensions[-1]["label"] if dimensions else strongest
    overall_data = result.get("overall") or {}
    total_questions = int(overall_data.get("total_questions") or 0)
    answered = int(overall_data.get("answered") or 0)
    correct = int(overall_data.get("correct") or 0)
    answered_not_correct = max(0, answered - correct)
    unanswered = int(overall_data.get("unanswered") or max(0, total_questions - answered))
    fallback_summary = (
        f"On this assessment, your weighted cognitive score was {overall_score:.1f}/100. "
        f"You answered {answered} of {total_questions} items: {correct} correct, "
        f"{answered_not_correct} answered but not correct and {unanswered} unanswered. "
        f"The relatively higher domain was {strongest}; {growth} showed comparatively lower performance "
        "on this attempt."
    )
    question_insights = [
        {
            "number": item.get("number"),
            "question": item.get("question"),
            "answer": item.get("user_answer"),
            "correct": bool(item.get("correct")),
            "insight": item.get("explanation") or "",
        }
        for item in (result.get("per_question") or [])
        if isinstance(item, dict)
    ]
    try:
        report_payload = generate_iq_report(
            module_id, module_name, questions, merged_answers, response_times, result
        )
    except Exception:
        report_payload = {
            "module": module_id,
            "module_name": module_name,
            "summary": fallback_summary,
            "short_description": fallback_summary,
            "timing_note": "",
            "dimensions": dimensions,
            "insights": [],
            "timing": result.get("timing") or {},
            "parameters": [],
            "insights_definition": [],
            "model": "template-fallback",
            "traitence_iq": result.get("traitence_iq") or {},
            "result": result,
            "interpretation": build_iq_interpretation(module_name, result, result.get("timing") or {}),
        }
    report_payload.setdefault(
        "interpretation",
        build_iq_interpretation(module_name, result, result.get("timing") or {}),
    )
    report_payload.setdefault("traitence_iq", result.get("traitence_iq") or {})
    report_payload["question_insights"] = question_insights
    summary = report_payload.get("summary") or fallback_summary
    archetype_payload = {}
    try:
        archetype_payload = select_archetype_and_figure(
            module_id, module_name, questions, merged_answers, result,
            use_ai=True, fetch_media=True,
            report=report_payload,
            module_def=load_module_definition(module_id),
        )
    except Exception:
        archetype_payload = {}
    if archetype_payload:
        report_payload["archetype"] = archetype_payload.get("archetype")
        report_payload["historical_figure"] = archetype_payload.get("historical_figure")
        report_payload["media_urls"] = archetype_payload.get("media_urls") or {}

    report_record = None
    if profile is not None:
        field_names = {field.name for field in IQReport._meta.concrete_fields}
        domain_kwargs = {}
        for domain, domain_data in domains.items():
            if domain not in field_names:
                continue
            try:
                domain_kwargs[domain] = float((domain_data or {}).get("score") or 0)
            except (TypeError, ValueError):
                continue
        report_record = IQReport.objects.create(
            user_profile=profile,
            parameters=report_payload["parameters"],
            insights=report_payload["insights"],
            summary=summary,
            report=report_payload,
            timing=report_payload["timing"],
            questions=questions,
            answers=merged_answers,
            question_insights=question_insights,
            archetype=archetype_payload.get("archetype") or {},
            historical_figure=archetype_payload.get("historical_figure") or {},
            media_urls=archetype_payload.get("media_urls") or {},
            overall_score=overall_score,
            traitence_iq=traitence_iq,
            completed_at=timezone.now(),
            **domain_kwargs,
        )
        send_report_ready_email(
            email or (profile.email if profile else ""),
            module_id,
            module_name,
            report_record.report_uid,
        )

    return Response({
        "success": True,
        "module_id": module_id,
        "module_name": module_name,
        "user_email": email or None,
        "score_id": None,
        "result": result,
        "report_id": report_record.id if report_record else None,
        "report_uid": report_record.report_uid if report_record else None,
        "report": report_payload,
    }, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def submit_module_assessment(request, module_name: str):
    data = request.data if hasattr(request, "data") else {}
    email = (data.get("email") or "").strip().lower()
    session_user = get_authenticated_user(request)
    if session_user is not None:
        user = session_user
        email = ((session_user.email or email) or "").strip().lower()
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"email": email, "name": (email or "").split("@")[0]}
        )
        if email and (profile.email or "").lower() != email:
            profile.email = email
            profile.save(update_fields=["email"])
    else:
        user, err = _get_or_create_email_user(email)
        if err:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"email": email, "name": email.split("@")[0]}
        )

    answers = data.get("answers") or {}
    response_times = data.get("response_times") or {}
    if not isinstance(answers, dict) or not isinstance(response_times, dict):
        return Response({"detail": "answers and response_times must be objects."}, status=status.HTTP_400_BAD_REQUEST)

    questions = _apply_question_overrides(_load_bank(module_name), data.get("questions"))
    if not questions:
        return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)

    clean_answers = {str(k): v for k, v in answers.items()}
    clean_times = {str(k): v for k, v in response_times.items()}
    result = compute_generic_scores(questions, clean_answers, clean_times)
    try:
        overall_score = float((result.get("overall") or {}).get("score") or 0)
    except (TypeError, ValueError):
        overall_score = 0.0
    module_id = str(data.get("module_id") or module_name.upper())
    module_title = str(data.get("module_name") or module_name.upper())
    completed_at = timezone.now()
    try:
        question_insights = generate_preference_insights(module_id.upper(), module_title, questions, clean_answers)
    except Exception:
        question_insights = []

    report_payload = None
    report_record = None
    archetype_payload = {}
    report_model = MODULE_REPORT_MODELS.get(module_id.upper())
    if report_model is not None:
        try:
            report_payload = generate_module_report(
                module_id.upper(), module_title, questions, clean_answers, clean_times, result
            )
        except requests.HTTPError as exc:
            detail = "AI rate limit reached. Please try again in a few minutes."
            status_code = status.HTTP_502_BAD_GATEWAY
            response = getattr(exc, "response", None)
            if response is not None and getattr(response, "status_code", None) == 429:
                status_code = status.HTTP_429_TOO_MANY_REQUESTS
            return Response({"detail": detail}, status=status_code)
        except Exception:
            return Response(
                {"detail": "Could not generate the AI report. Please try again."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        try:
            archetype_payload = select_archetype_and_figure(
                module_id.upper(), module_title, questions, clean_answers, result,
                report=report_payload,
                module_def=load_module_definition(module_id.upper()),
            )
        except Exception:
            archetype_payload = {}
        if archetype_payload:
            report_payload["archetype"] = archetype_payload.get("archetype")
            report_payload["historical_figure"] = archetype_payload.get("historical_figure")
            report_payload["media_urls"] = archetype_payload.get("media_urls") or {}
        try:
            report_payload["short_description"] = generate_short_description(module_title, result, report_payload)
        except Exception:
            report_payload["short_description"] = ""
        report_payload["question_insights"] = question_insights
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
            insights=report_payload.get("insights") or report_payload.get("insights_definition") or [],
            summary=report_payload.get("summary") or "",
            report=report_payload,
            timing=report_payload.get("timing") or {},
            questions=questions,
            answers=clean_answers,
            question_insights=question_insights,
            archetype=archetype_payload.get("archetype") or {},
            historical_figure=archetype_payload.get("historical_figure") or {},
            media_urls=archetype_payload.get("media_urls") or {},
            overall_score=overall_score,
            completed_at=timezone.now(),
            **domain_kwargs,
        )
        figure_image_url = _highest_scoring_figure_image(profile)
        if figure_image_url and profile.avatar != figure_image_url:
            profile.avatar = figure_image_url
            profile.save(update_fields=["avatar"])
        send_report_ready_email(
            email or (profile.email if profile else ""),
            module_id,
            module_title,
            report_record.report_uid,
        )

    return Response({
        "success": True,
        "module_id": module_id,
        "module_name": module_title,
        "user_email": email,
        "score_id": None,
        "result": result,
        "report_id": report_record.id if report_record else None,
        "report_uid": report_record.report_uid if report_record else None,
        "report": report_payload,
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def module_report_history(request, module_name: str):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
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
        "overall_score",
        "traitence_iq",
        "upvotes",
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
        model.objects.filter(user_profile__user=user)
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
                "report_uid": record.report_uid,
                "completed_at": record.completed_at,
                "overall_score": record.overall_score,
                "traitence_iq": getattr(record, "traitence_iq", None),
                "upvotes": record.upvotes,
                "domains": domains,
            }
        )
    return Response({"module_id": code, "history": history})


def _find_report(user, *, report_id: int | None = None, report_uid: str | None = None):
    for module_code, model in MODULE_REPORT_MODELS.items():
        records = model.objects.filter(user_profile__user=user)
        if report_uid is not None:
            candidate = records.filter(report_uid__iexact=report_uid).first()
        else:
            candidate = records.filter(id=report_id).first()
        if candidate is not None:
            return candidate, module_code
    return None, None


def _report_detail(request, *, report_id: int | None = None, report_uid: str | None = None):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    record, code = _find_report(user, report_id=report_id, report_uid=report_uid)
    if record is None:
        return Response({"detail": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

    report = record.report or {}
    result = report.get("result")
    if not isinstance(result, dict):
        result = {"domains": {}, "per_question": []}
    raw_domains = result.get("domains") or {}
    dimensions = [
        {
            "key": key,
            "label": (value or {}).get("label") or key.replace("_", " ").title(),
            "score": (value or {}).get("score") or 0,
        }
        for key, value in raw_domains.items()
        if isinstance(value, dict)
    ]
    if not dimensions and isinstance(report.get("dimensions"), list):
        dimensions = report["dimensions"]

    return Response({
        "success": True,
        "module_id": code,
        "module_name": report.get("module_name") or code,
        "report_id": record.id,
        "report_uid": record.report_uid,
        "completed_at": record.completed_at,
        "overall_score": record.overall_score,
        "result": result,
        "report": report,
        "dimensions": dimensions,
        "questions": record.questions or [],
        "answers": record.answers or {},
        "question_insights": record.question_insights or [],
        "timing": record.timing or report.get("timing") or {},
        "archetype": record.archetype or report.get("archetype") or {},
        "historical_figure": record.historical_figure or report.get("historical_figure") or {},
        "media_urls": record.media_urls or {},
        "score_id": None,
    })


@api_view(["GET"])
@permission_classes([AllowAny])
def report_detail_by_uid(request, report_uid: str):
    return _report_detail(request, report_uid=str(report_uid).strip().upper())


@api_view(["GET"])
@permission_classes([AllowAny])
def report_detail_by_id(request, report_id: int):
    return _report_detail(request, report_id=report_id)


def _report_pdf(request, *, report_id: int | None = None, report_uid: str | None = None):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    record, code = _find_report(user, report_id=report_id, report_uid=report_uid)
    if record is None:
        return Response({"detail": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

    pdf_bytes = build_report_pdf(record, code or "")
    filename = f"Traitence-{code or 'Assessment'}-{record.report_uid}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    return response


@api_view(["GET"])
@permission_classes([AllowAny])
def report_pdf_by_uid(request, report_uid: str):
    return _report_pdf(request, report_uid=str(report_uid).strip().upper())


@api_view(["GET"])
@permission_classes([AllowAny])
def report_pdf_by_id(request, report_id: int):
    return _report_pdf(request, report_id=report_id)


def _certificate_payload(record, code: str) -> dict:
    report = record.report or {}
    profile = getattr(record, "user_profile", None)
    recipient = (getattr(profile, "name", "") or "").strip() or None
    email = (getattr(profile, "email", "") or "").strip()
    if not recipient and email and "@" in email:
        local = email.split("@", 1)[0].replace(".", " ").replace("_", " ").replace("-", " ").strip()
        recipient = " ".join(part.capitalize() for part in local.split() if part) or "Traitence Member"
    return {
        "certificate_id": f"TC-{record.report_uid}",
        "report_uid": record.report_uid,
        "recipient_name": recipient or "Traitence Member",
        "module_id": code,
        "module_name": report.get("module_name") or code,
        "completed_at": record.completed_at,
        "verify_url": verify_url(record),
    }


def _report_certificate(request, *, report_id: int | None = None, report_uid: str | None = None):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    record, code = _find_report(user, report_id=report_id, report_uid=report_uid)
    if record is None:
        return Response({"detail": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

    pdf_bytes = build_certificate_pdf(record, code or "")
    filename = f"Traitence-Certificate-{code or 'Assessment'}-{record.report_uid}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    return response


@api_view(["GET"])
@permission_classes([AllowAny])
def report_certificate_by_uid(request, report_uid: str):
    return _report_certificate(request, report_uid=str(report_uid).strip().upper())


@api_view(["GET"])
@permission_classes([AllowAny])
def report_certificate_by_id(request, report_id: int):
    return _report_certificate(request, report_id=report_id)


@api_view(["GET"])
@permission_classes([AllowAny])
def verify_certificate(request, report_uid: str):
    uid = str(report_uid or "").strip().upper()
    for module_code, model in MODULE_REPORT_MODELS.items():
        record = model.objects.filter(report_uid__iexact=uid).select_related("user_profile").first()
        if record is not None:
            payload = _certificate_payload(record, module_code)
            return Response({"valid": True, "certificate": payload})
    return Response({"valid": False, "detail": "Certificate not found."}, status=status.HTTP_404_NOT_FOUND)


@api_view(["POST"])
@permission_classes([AllowAny])
def regenerate_report_insights(request, report_id: int):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    request_data = request.data if hasattr(request, "data") else {}
    requested_code = str(request_data.get("module_id") or request_data.get("module_name") or "").strip().upper()
    candidates = (
        [(requested_code, MODULE_REPORT_MODELS[requested_code])]
        if requested_code in MODULE_REPORT_MODELS
        else MODULE_REPORT_MODELS.items()
    )
    record = None
    module_id = ""
    for code, model in candidates:
        candidate = model.objects.filter(id=report_id, user_profile__user=user).first()
        if candidate is not None:
            record = candidate
            module_id = code
            break
    if record is None:
        return Response({"detail": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

    questions = record.questions if isinstance(record.questions, list) else []
    answers = record.answers if isinstance(record.answers, dict) else {}
    module_title = (record.report or {}).get("module_name") or module_id
    try:
        insights = generate_preference_insights(module_id, str(module_title), questions, answers)
    except Exception:
        return Response({"detail": "Could not generate answer interpretations."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    record.question_insights = insights
    report_payload = record.report if isinstance(record.report, dict) else {}
    report_payload["question_insights"] = insights
    record.report = report_payload
    record.save(update_fields=["question_insights", "report"])

    return Response(
        {
            "success": True,
            "report_id": record.id,
            "question_insights": insights,
            "questions": questions,
            "answers": answers,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def rate_report(request, report_id: int):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    request_data = request.data if hasattr(request, "data") else {}
    requested_code = str(request_data.get("module_id") or request_data.get("module_name") or "").strip().upper()
    try:
        rating = int(request_data.get("rating"))
    except (TypeError, ValueError):
        rating = 0
    if rating < 1 or rating > 5:
        return Response({"detail": "Rating must be between 1 and 5."}, status=status.HTTP_400_BAD_REQUEST)

    candidates = (
        [(requested_code, MODULE_REPORT_MODELS[requested_code])]
        if requested_code in MODULE_REPORT_MODELS
        else MODULE_REPORT_MODELS.items()
    )
    record = None
    model = None
    for code, candidate_model in candidates:
        candidate = candidate_model.objects.filter(id=report_id, user_profile__user=user).first()
        if candidate is not None:
            record = candidate
            model = candidate_model
            break
    if record is None or model is None:
        return Response({"detail": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

    previous = model.objects.exclude(id=record.id).order_by("-completed_at", "-created_at").first()
    base = int(previous.upvotes or 0) if previous else 0
    model.objects.filter(id=record.id).update(upvotes=base + rating)
    record.refresh_from_db(fields=["upvotes"])
    return Response({"success": True, "report_id": record.id, "upvotes": record.upvotes}, status=status.HTTP_200_OK)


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


def _clean_mobile(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    out = "".join(ch for ch in raw if ch.isdigit() or ch == "+")
    if out.count("+") > 1 or ("+" in out and not out.startswith("+")):
        out = "+" + out.replace("+", "") if raw.startswith("+") else out.replace("+", "")
    return out


def _mobile_digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def profile_view(request):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={"email": (user.email or "").lower(), "name": ""},
    )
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
        if "name" in data:
            name = str(data.get("name") or "").strip()
            if not name:
                return Response({"detail": "Enter your name."}, status=status.HTTP_400_BAD_REQUEST)
            profile.name = name
        if "mobile" in data:
            mobile = _clean_mobile(data.get("mobile"))
            digits = _mobile_digits(mobile)
            if len(digits) < 7:
                return Response({"detail": "Enter a valid phone number."}, status=status.HTTP_400_BAD_REQUEST)
            taken = False
            for other in UserProfile.objects.exclude(pk=profile.pk).exclude(mobile="").only("id", "mobile"):
                if _mobile_digits(other.mobile) == digits:
                    taken = True
                    break
            if taken:
                return Response({"detail": "That phone number is already in use."}, status=status.HTTP_400_BAD_REQUEST)
            profile.mobile = mobile
        if "avatar" in data:
            profile.avatar = str(data.get("avatar") or "")
        if "show_public_details" in data:
            value = data.get("show_public_details")
            profile.show_public_details = (
                value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}
            )
        # subscription status is server-controlled
        if not profile.email:
            profile.email = (user.email or "").lower()
        profile.save()
    return Response(_profile_payload(profile))


def _mask_email(value: str) -> str:
    value = (value or "").strip()
    if "@" not in value:
        return "****" if value else ""
    local, domain = value.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "***"
    else:
        masked_local = local[0] + "*" * max(3, len(local) - 2) + local[-1]
    if "." in domain:
        name, tld = domain.rsplit(".", 1)
        masked_domain = (name[:1] + "***" + "." + tld) if name else ("***." + tld)
    else:
        masked_domain = domain[:1] + "***" if domain else "***"
    return f"{masked_local}@{masked_domain}"


def _mask_phone(value: str) -> str:
    raw = (value or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) <= 2:
        return "*" * len(digits) if digits else ""
    return "*" * (len(digits) - 2) + digits[-2:]


def _completed_reports(user) -> list[dict]:
    items = []
    for code, model in MODULE_REPORT_MODELS.items():
        records = model.objects.filter(user_profile__user=user).order_by("-completed_at", "-created_at")
        for record in records:
            report = record.report or {}
            top_dimension = None
            dimensions = report.get("dimensions")
            if isinstance(dimensions, list):
                ranked = [
                    (float(dim.get("score") or 0), dim.get("label"))
                    for dim in dimensions
                    if isinstance(dim, dict) and dim.get("label")
                ]
                if ranked:
                    top_dimension = max(ranked, key=lambda item: item[0])[1]
            archetype = record.archetype or report.get("archetype") or {}
            historical = record.historical_figure or report.get("historical_figure") or {}
            media_urls = record.media_urls or report.get("media_urls") or {}
            archetype_media = media_urls.get("archetype") or {}
            historical_media = media_urls.get("historical_figure") or {}
            archetype_image_url = (
                archetype.get("image_url")
                or archetype_media.get("image_url")
                or archetype.get("image_path")
            )
            historical_image_url = (
                historical.get("image_url")
                or historical_media.get("image_url")
                or historical.get("image_path")
            )
            archetype_payload = None
            if archetype:
                archetype_payload = {
                    "id": archetype.get("id"),
                    "name": archetype.get("name"),
                    "tagline": archetype.get("tagline"),
                    "theme": archetype.get("theme"),
                    "image_url": archetype_image_url,
                    "image_query": archetype.get("image_query"),
                }
            historical_payload = None
            if historical:
                historical_payload = {
                    "id": historical.get("id"),
                    "name": historical.get("name"),
                    "role": historical.get("role"),
                    "image_url": historical_image_url,
                }
            items.append(
                {
                    "module_id": code,
                    "module_name": report.get("module_name") or code,
                    "overall_score": record.overall_score,
                    "traitence_iq": getattr(record, "traitence_iq", None),
                    "upvotes": record.upvotes,
                    "completed_at": record.completed_at,
                    "report_id": record.id,
                    "report_uid": record.report_uid,
                    "top_dimension": top_dimension,
                    "short_description": report.get("short_description") or record.summary or report.get("summary") or "",
                    "archetype": archetype_payload,
                    "historical_figure": historical_payload,
                }
            )
    items.sort(
        key=lambda item: item["completed_at"].timestamp() if item["completed_at"] else 0.0,
        reverse=True,
    )
    return items


@api_view(["GET"])
@permission_classes([AllowAny])
def module_upvotes(request):
    user_count = User.objects.count() or 1
    data = {}
    for code, model in MODULE_REPORT_MODELS.items():
        latest = model.objects.order_by("-completed_at", "-created_at").values_list("upvotes", flat=True).first()
        data[code] = int((latest or 0) // user_count)
    return Response({"upvotes": data})


@api_view(["GET"])
@permission_classes([AllowAny])
def me_view(request):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={"email": (user.email or "").lower(), "name": (user.email or "").split("@")[0]},
    )
    if not profile.email:
        profile.email = (user.email or "").lower()
        profile.save(update_fields=["email"])
    payload = _profile_payload(profile)
    payload["completed"] = _completed_reports(user)
    return Response(payload)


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

    completed = _completed_reports(profile.user)

    real_email = profile.email or profile.user.email or ""
    real_mobile = profile.mobile or ""
    show_public = profile.show_public_details
    details = {
        "email": real_email if show_public else _mask_email(real_email),
        "mobile": real_mobile if show_public else _mask_phone(real_mobile),
        "is_masked": not show_public,
    }
    if not real_email and not real_mobile:
        details = None

    return Response(
        {
            "username": profile.username,
            "name": profile.name or profile.username or "Traitence member",
            "avatar": profile.avatar,
            "details": details,
            "completed": completed,
        }
    )
