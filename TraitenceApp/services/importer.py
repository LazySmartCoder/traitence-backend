"""Idempotent import of the Traitence master question bank into the database."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from pathlib import Path

from django.db import transaction

from ..models import (
    AnswerOption,
    AssessmentDimension,
    AssessmentModule,
    Question,
    QuestionBankIssue,
    QuestionnaireVersion,
)
from .question_bank import ParsedModule, parse_question_bank_file


def _estimate_duration_minutes(module: ParsedModule) -> int:
    objective = 0
    likert = 0
    open_ended = 0
    for question in module.questions:
        if question.question_type == 'mcq':
            objective += 1
        elif question.question_type == 'open_ended':
            open_ended += 1
        else:
            likert += 1
    minutes = objective * 1.0 + likert * 0.6 + open_ended * 5.0
    return max(5, int(round(minutes)))


def _module_description(module: ParsedModule) -> str:
    dimension_names = ', '.join(
        dimension.name for dimension in module.dimensions
    )
    title = module.title.title()
    return (
        f'{title}. Original draft items covering {dimension_names}. '
        'Not a validated psychometric instrument; no clinical diagnoses, '
        'IQ scores or population percentiles are produced.'
    )


def _module_instructions(module: ParsedModule) -> str:
    parts = []
    if module.standard_instructions:
        parts.append(module.standard_instructions)
    for note in module.notes:
        if note.startswith(('Answer for', 'Questions ')):
            parts.append(note)
    return ' '.join(parts)


def _dimension_description(notes: list[str]) -> str:
    return ' '.join(notes)


def import_question_bank(
    path: str | Path,
    *,
    version: str = '1.0',
) -> dict:
    parsed = parse_question_bank_file(path, version=version)
    source_path = Path(path)

    modules_created = 0
    modules_updated = 0
    questions_created = 0
    questions_updated = 0
    options_written = 0
    excluded_questions = 0

    parsed_slugs = [module.slug for module in parsed.modules]

    with transaction.atomic():
        questionnaire_version, _ = QuestionnaireVersion.objects.update_or_create(
            code=parsed.version,
            defaults={
                'source_file': str(source_path),
                'source_checksum': parsed.checksum,
                'total_modules': len(parsed.modules),
                'total_questions': parsed.total_questions,
                'is_active': True,
                'notes': (
                    'Imported from the Traitence master question bank. '
                    'Original draft items; not validated psychometric instruments.'
                ),
            },
        )

        QuestionBankIssue.objects.filter(version=questionnaire_version).delete()

        for module_data in parsed.modules:
            module, created = AssessmentModule.objects.update_or_create(
                slug=module_data.slug,
                defaults={
                    'display_code': module_data.display_code,
                    'order': module_data.order,
                    'title': module_data.title,
                    'description': _module_description(module_data),
                    'instructions': _module_instructions(module_data),
                    'estimated_duration_minutes': _estimate_duration_minutes(module_data),
                    'version': questionnaire_version,
                    'is_active': True,
                    'metadata': {
                        'duration_heuristic': True,
                        'source_title': module_data.title,
                        'source_notes': [
                            note for note in module_data.notes
                            if not note.startswith('KEY')
                        ],
                        'dimension_count': len(module_data.dimensions),
                        'question_count': len(module_data.questions),
                    },
                },
            )
            if created:
                modules_created += 1
            else:
                modules_updated += 1

            dimension_map: dict[int, AssessmentDimension] = {}
            for dimension_data in module_data.dimensions:
                dimension, _ = AssessmentDimension.objects.update_or_create(
                    module=module,
                    order=dimension_data.order,
                    defaults={
                        'name': dimension_data.name,
                        'scoring_kind': dimension_data.scoring_kind,
                        'scale_label': dimension_data.scale_label,
                        'description': _dimension_description(dimension_data.notes),
                        'min_completion_ratio': 0.80,
                        'metadata': {
                            'source_name': dimension_data.name,
                            'question_count': len(dimension_data.questions),
                        },
                    },
                )
                dimension_map[dimension_data.order] = dimension

            for dimension_data in module_data.dimensions:
                dimension = dimension_map[dimension_data.order]
                for question_data in dimension_data.questions:
                    code = f'{module.slug}-{question_data.order}'
                    is_objective = question_data.question_type == 'mcq'
                    question, question_created = Question.objects.update_or_create(
                        code=code,
                        defaults={
                            'module': module,
                            'dimension': dimension,
                            'version': questionnaire_version,
                            'order': question_data.order,
                            'text': question_data.text,
                            'question_type': question_data.question_type,
                            'is_reverse_scored': question_data.is_reverse_scored,
                            'is_objective': is_objective,
                            'is_preference': question_data.is_preference,
                            'is_active': question_data.is_active,
                            'is_excluded': not question_data.is_active,
                            'exclusion_reason': question_data.exclusion_reason,
                            'scoring_weight': Decimal('1.000'),
                            'max_score': Decimal('1.000'),
                            'metadata': {
                                'markers': question_data.markers,
                                'source_line': question_data.source_line,
                                'source_dimension': dimension_data.name,
                                'scale_label': dimension_data.scale_label,
                            },
                        },
                    )
                    if question_created:
                        questions_created += 1
                    else:
                        questions_updated += 1
                    if not question_data.is_active:
                        excluded_questions += 1

                    valid_orders = []
                    for option_data in question_data.options:
                        AnswerOption.objects.update_or_create(
                            question=question,
                            order=option_data.order,
                            defaults={
                                'text': option_data.text,
                                'value': option_data.value,
                                'is_correct': option_data.is_correct,
                                'metadata': {},
                            },
                        )
                        valid_orders.append(option_data.order)
                        options_written += 1

                    question.options.exclude(order__in=valid_orders).delete()

            source_question_orders = {q.order for q in module_data.questions}
            Question.objects.filter(module=module).exclude(
                order__in=source_question_orders,
            ).delete()

            source_dimension_orders = {d.order for d in module_data.dimensions}
            AssessmentDimension.objects.filter(module=module).exclude(
                order__in=source_dimension_orders,
            ).delete()

        AssessmentModule.objects.exclude(slug__in=parsed_slugs).update(is_active=False)

        for issue in parsed.issues:
            module = AssessmentModule.objects.filter(
                slug=issue.get('module_slug'),
            ).first()
            question = None
            if module and issue.get('question_order') is not None:
                question = Question.objects.filter(
                    code=f"{module.slug}-{issue['question_order']}",
                ).first()
            QuestionBankIssue.objects.create(
                version=questionnaire_version,
                module=module,
                question=question,
                severity=issue.get('severity', 'warning'),
                code=issue.get('code', ''),
                message=issue.get('message', ''),
                details=issue.get('details', {}),
            )

        questionnaire_version.total_modules = AssessmentModule.objects.filter(
            version=questionnaire_version,
        ).count()
        questionnaire_version.total_questions = Question.objects.filter(
            version=questionnaire_version,
        ).count()
        questionnaire_version.save(
            update_fields=['total_modules', 'total_questions', 'imported_at'],
        )

    severity_counts = Counter(issue.get('severity') for issue in parsed.issues)
    per_module = []
    for module_data in parsed.modules:
        module_questions = module_data.questions
        active = sum(1 for q in module_questions if q.is_active)
        per_module.append({
            'order': module_data.order,
            'slug': module_data.slug,
            'title': module_data.title,
            'dimensions': len(module_data.dimensions),
            'questions': len(module_questions),
            'active_questions': active,
            'excluded_questions': len(module_questions) - active,
            'objective_questions': sum(
                1 for q in module_questions if q.question_type == 'mcq'
            ),
            'open_ended_questions': sum(
                1 for q in module_questions if q.question_type == 'open_ended'
            ),
        })

    return {
        'version': parsed.version,
        'source_file': str(source_path),
        'checksum': parsed.checksum,
        'modules_total': len(parsed.modules),
        'modules_created': modules_created,
        'modules_updated': modules_updated,
        'questions_total': parsed.total_questions,
        'questions_created': questions_created,
        'questions_updated': questions_updated,
        'questions_excluded': excluded_questions,
        'options_written': options_written,
        'issues_total': len(parsed.issues),
        'issues_by_severity': dict(severity_counts),
        'per_module': per_module,
        'issues': parsed.issues,
    }
