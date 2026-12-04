"""Deterministic, centralized scoring engine for every assessment module.

All scoring rules live here (and nowhere on the client):

* Objective MCQ items score 1 for a correct option and 0 otherwise.
* Likert items use the 1-5 response scale.
* Reverse-scored items are corrected with ``offset - response`` (offset = 6).
* Dimension normalization is ``((mean - 1) / 4) * 100`` and is clamped to 0-100.
* Preference and interest dimensions are reported as independent profiles, not
  as a single "success" score.
* Open-ended / creative items are rubric based. When no evaluator is configured
  the result is marked pending; scores are never invented.
* Missing responses are excluded from means rather than counted as zero.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import (
    AssessmentAttempt,
    AssessmentResult,
    DimensionScore,
    Question,
    QuestionResponse,
    ScoringKind,
)

ZERO = Decimal('0.000')


def _quantize(value: Decimal, places: str = '0.01') -> Decimal:
    return Decimal(value).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _is_answered(response: QuestionResponse | None) -> bool:
    if response is None:
        return False
    if response.selected_option_id:
        return True
    if response.numeric_value is not None:
        return True
    return bool(response.text_value and response.text_value.strip())


def _response_corrected_value(
    question: Question,
    response: QuestionResponse | None,
) -> Decimal | None:
    if response is None:
        return None
    value = response.numeric_value
    if value is None and response.selected_option_id:
        value = response.selected_option.value
    if value is None:
        return None
    if question.is_reverse_scored:
        value = settings.ASSESSMENT_REVERSE_SCORING_OFFSET - value
    return Decimal(value)


def score_response_payload(
    question: Question,
    *,
    option=None,
    numeric_value: int | None = None,
    text_value: str = '',
) -> dict:
    """Return the persisted fields for a single response.

    This is the only place a response is translated into a score, ensuring a
    client can never submit a score directly.
    """
    if question.question_type == Question.QuestionType.MCQ:
        is_correct = bool(option and option.is_correct)
        raw_score = Decimal('1.000') if is_correct else ZERO
        return {
            'selected_option': option,
            'numeric_value': option.value if option else None,
            'text_value': '',
            'is_correct': is_correct,
            'raw_score': raw_score,
            'corrected_value': None,
        }

    if question.question_type in {
        Question.QuestionType.LIKERT,
        Question.QuestionType.PREFERENCE,
    }:
        value = numeric_value
        if value is None and option is not None:
            value = option.value
        corrected = value
        if value is not None and question.is_reverse_scored:
            corrected = settings.ASSESSMENT_REVERSE_SCORING_OFFSET - value
        return {
            'selected_option': option,
            'numeric_value': value,
            'text_value': '',
            'is_correct': None,
            'raw_score': Decimal(corrected) if corrected is not None else None,
            'corrected_value': Decimal(corrected) if corrected is not None else None,
        }

    return {
        'selected_option': None,
        'numeric_value': None,
        'text_value': text_value,
        'is_correct': None,
        'raw_score': None,
        'corrected_value': None,
    }


def refresh_attempt_progress(attempt: AssessmentAttempt) -> AssessmentAttempt:
    total = attempt.module.questions.filter(is_active=True).count()
    answered = (
        attempt.responses.filter(question__is_active=True)
        .filter(
            Q(selected_option__isnull=False)
            | Q(numeric_value__isnull=False)
            | ~Q(text_value=''),
        )
        .count()
    )
    attempt.total_question_count = total
    attempt.answered_count = answered
    attempt.completion_ratio = (answered / total) if total else 0.0
    attempt.save(
        update_fields=[
            'total_question_count',
            'answered_count',
            'completion_ratio',
            'updated_at',
        ],
    )
    return attempt


def _dimension_status_from_completion(
    completion_ratio: float,
    min_ratio: float,
) -> bool:
    return completion_ratio + 1e-9 >= min_ratio


@transaction.atomic
def score_attempt(attempt: AssessmentAttempt) -> AssessmentResult:
    refresh_attempt_progress(attempt)

    questions = list(
        attempt.module.questions.filter(is_active=True).select_related('dimension'),
    )
    questions_by_id = {question.id: question for question in questions}
    responses = {
        response.question_id: response
        for response in attempt.responses.select_related('selected_option').all()
        if response.question_id in questions_by_id
    }
    dimensions = list(attempt.module.dimensions.all())

    result, _ = AssessmentResult.objects.update_or_create(
        attempt=attempt,
        defaults={
            'engine_version': getattr(settings, 'ASSESSMENT_ENGINE_VERSION', '1.0.0'),
        },
    )
    result.dimension_scores.all().delete()

    self_report: dict = {}
    preference_profile: dict = {}
    objective_correct = Decimal('0')
    objective_max = Decimal('0')
    has_open_ended_response = False

    min_default = getattr(settings, 'ASSESSMENT_MIN_COMPLETION_RATIO', 0.80)

    for dimension in dimensions:
        dimension_questions = [
            question for question in questions
            if question.dimension_id == dimension.id
        ]
        if not dimension_questions:
            continue

        total = len(dimension_questions)
        answered_responses = [
            responses[question.id]
            for question in dimension_questions
            if _is_answered(responses.get(question.id))
        ]
        answered = len(answered_responses)
        completion_ratio = (answered / total) if total else 0.0
        min_ratio = dimension.min_completion_ratio or min_default
        meets_threshold = _dimension_status_from_completion(completion_ratio, min_ratio)

        raw_mean: Decimal | None = None
        normalized: Decimal | None = None
        status = DimensionScore.Status.SCORED
        metadata: dict = {}

        if dimension.scoring_kind == ScoringKind.OBJECTIVE:
            correct = 0
            for question in dimension_questions:
                response = responses.get(question.id)
                if response and response.selected_option and response.selected_option.is_correct:
                    correct += 1
            objective_correct += Decimal(correct)
            objective_max += Decimal(total)
            metadata = {
                'correct': correct,
                'graded_questions': total,
            }
            if not meets_threshold:
                status = DimensionScore.Status.INSUFFICIENT_DATA
            else:
                normalized = _quantize(
                    (Decimal(correct) / Decimal(total)) * Decimal('100'),
                )

        elif dimension.scoring_kind in {
            ScoringKind.LIKERT,
            ScoringKind.INTEREST,
            ScoringKind.PREFERENCE,
        }:
            values = [
                value
                for value in (
                    _response_corrected_value(question, responses.get(question.id))
                    for question in dimension_questions
                )
                if value is not None
            ]
            if values:
                raw_mean = _quantize(sum(values) / Decimal(len(values)), '0.001')
            if not meets_threshold or raw_mean is None:
                status = DimensionScore.Status.INSUFFICIENT_DATA
            else:
                normalized = _quantize(
                    ((raw_mean - Decimal('1')) / Decimal('4')) * Decimal('100'),
                )
                normalized = max(Decimal('0'), min(Decimal('100'), normalized))

            profile = {
                'raw_mean': float(raw_mean) if raw_mean is not None else None,
                'normalized_score': float(normalized) if normalized is not None else None,
                'answered': answered,
                'total': total,
                'completion_ratio': round(completion_ratio, 4),
                'status': status,
                'direction': 'preference' if dimension.scoring_kind != ScoringKind.LIKERT else 'trait',
            }
            self_report[dimension.name] = profile
            if dimension.scoring_kind in {
                ScoringKind.INTEREST,
                ScoringKind.PREFERENCE,
            }:
                preference_profile[dimension.name] = profile

        elif dimension.scoring_kind == ScoringKind.OPEN_ENDED:
            if answered:
                has_open_ended_response = True
            status = DimensionScore.Status.PENDING_EVALUATION
            metadata = {
                'note': (
                    'Rubric-based creative task. Scores remain pending because '
                    'no evaluator is configured; no score is fabricated.'
                ),
            }

        DimensionScore.objects.create(
            result=result,
            dimension=dimension,
            name=dimension.name,
            scoring_kind=dimension.scoring_kind,
            answered=answered,
            total=total,
            completion_ratio=round(completion_ratio, 4),
            raw_mean=raw_mean,
            normalized_score=normalized,
            status=status,
            metadata=metadata,
        )

    total_questions = len(questions)
    answered_total = sum(
        1 for question in questions if _is_answered(responses.get(question.id))
    )
    overall_completion = (answered_total / total_questions) if total_questions else 0.0

    objective_percentage = None
    if objective_max > 0:
        objective_percentage = _quantize(
            (objective_correct / objective_max) * Decimal('100'),
        )

    if has_open_ended_response:
        result_status = AssessmentResult.Status.PENDING_EVALUATION
        attempt_status = AssessmentAttempt.Status.PENDING_EVALUATION
    elif overall_completion + 1e-9 < min_default:
        result_status = AssessmentResult.Status.INSUFFICIENT_DATA
        attempt_status = AssessmentAttempt.Status.INSUFFICIENT_DATA
    else:
        result_status = AssessmentResult.Status.COMPLETE
        attempt_status = AssessmentAttempt.Status.SCORED

    result.status = result_status
    result.objective_score = objective_correct
    result.objective_max = objective_max
    result.objective_percentage = objective_percentage
    result.self_report = self_report
    result.preference_profile = preference_profile
    result.creative_evaluation = {
        'status': (
            'pending' if has_open_ended_response else 'not_applicable'
        ),
        'evaluator_configured': bool(
            getattr(settings, 'ASSESSMENT_CREATIVE_EVALUATOR_CONFIGURED', False),
        ),
        'note': (
            'Rubric-based; detailed creative scores require a configured '
            'human evaluator and are never generated automatically.'
        ),
    }
    result.overall_completion_ratio = round(overall_completion, 4)
    result.is_final = result_status == AssessmentResult.Status.COMPLETE
    result.save()

    now = timezone.now()
    attempt.status = attempt_status
    attempt.scored_at = now
    if attempt.submitted_at is None:
        attempt.submitted_at = now
    attempt.save(
        update_fields=[
            'status',
            'scored_at',
            'submitted_at',
            'total_question_count',
            'answered_count',
            'completion_ratio',
            'updated_at',
        ],
    )
    return result
