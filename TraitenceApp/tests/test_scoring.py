from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from TraitenceApp.models import (
    AssessmentAttempt,
    AssessmentModule,
    Question,
    QuestionResponse,
    ScoringKind,
)
from TraitenceApp.services.importer import import_question_bank
from TraitenceApp.services.scoring import (
    score_attempt,
    score_response_payload,
)
from django.conf import settings

User = get_user_model()


def answer(attempt, question, *, option=None, value=None, text=''):
    payload = score_response_payload(
        question,
        option=option,
        numeric_value=value,
        text_value=text,
    )
    return QuestionResponse.objects.update_or_create(
        attempt=attempt,
        question=question,
        defaults=payload,
    )[0]


def new_attempt(user, slug):
    module = AssessmentModule.objects.get(slug=slug)
    return AssessmentAttempt.objects.create(
        user=user,
        module=module,
        version=module.version,
        total_question_count=module.questions.filter(is_active=True).count(),
    )


class ScoringEngineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        import_question_bank(settings.ASSESSMENT_QUESTION_BANK_FILE)
        cls.user = User.objects.create_user('scorer', password='pass12345')

    def test_reverse_scoring_and_standard_scoring(self):
        reverse_question = Question.objects.get(code='emotional-intelligence-4')
        forward_question = Question.objects.get(code='emotional-intelligence-1')

        reverse_payload = score_response_payload(reverse_question, numeric_value=2)
        self.assertEqual(reverse_payload['corrected_value'], Decimal('4'))

        forward_payload = score_response_payload(forward_question, numeric_value=2)
        self.assertEqual(forward_payload['corrected_value'], Decimal('2'))

    def test_objective_scoring_all_correct(self):
        attempt = new_attempt(self.user, 'iq')
        for question in attempt.module.questions.filter(is_active=True):
            correct = question.options.get(is_correct=True)
            answer(attempt, question, option=correct)

        result = score_attempt(attempt)
        self.assertEqual(result.objective_max, Decimal('38.000'))
        self.assertEqual(result.objective_score, Decimal('38.000'))
        self.assertEqual(result.objective_percentage, Decimal('100.00'))
        self.assertEqual(result.status, 'complete')
        self.assertEqual(attempt.status, 'scored')

    def test_objective_scoring_all_wrong(self):
        attempt = new_attempt(self.user, 'iq')
        for question in attempt.module.questions.filter(is_active=True):
            wrong = question.options.filter(is_correct=False).first()
            answer(attempt, question, option=wrong)

        result = score_attempt(attempt)
        self.assertEqual(result.objective_score, Decimal('0.000'))
        self.assertEqual(result.objective_percentage, Decimal('0.00'))

    def test_likert_normalization_is_50_for_neutral(self):
        attempt = new_attempt(self.user, 'emotional-intelligence')
        for question in attempt.module.questions.filter(is_active=True):
            answer(attempt, question, value=3)

        result = score_attempt(attempt)
        self.assertEqual(result.status, 'complete')
        for dimension_score in result.dimension_scores.all():
            self.assertEqual(float(dimension_score.normalized_score), 50.0)
            self.assertEqual(dimension_score.status, 'scored')

    def test_missing_responses_are_not_zero_and_threshold_applies(self):
        attempt = new_attempt(self.user, 'emotional-intelligence')
        first_dimension = attempt.module.dimensions.get(order=1)
        questions = list(first_dimension.questions.filter(is_active=True))
        self.assertEqual(len(questions), 5)

        non_reverse_questions = [
            question for question in questions if not question.is_reverse_scored
        ][:4]
        self.assertEqual(len(non_reverse_questions), 4)
        for question in non_reverse_questions:
            answer(attempt, question, value=4)

        result = score_attempt(attempt)
        dimension_score = result.dimension_scores.get(dimension=first_dimension)
        self.assertEqual(dimension_score.status, 'scored')
        self.assertEqual(float(dimension_score.raw_mean), 4.0)
        self.assertEqual(dimension_score.answered, 4)
        self.assertEqual(dimension_score.total, 5)

        second_attempt = new_attempt(self.user, 'emotional-intelligence')
        for question in non_reverse_questions[:3]:
            answer(second_attempt, question, value=4)
        second_result = score_attempt(second_attempt)
        second_dimension = second_result.dimension_scores.get(
            dimension=first_dimension,
        )
        self.assertEqual(second_dimension.status, 'insufficient_data')
        self.assertIsNone(second_dimension.normalized_score)

    def test_preference_profiles_are_independent(self):
        attempt = new_attempt(self.user, 'career-life')
        for question in attempt.module.questions.filter(is_active=True):
            answer(attempt, question, value=4)

        result = score_attempt(attempt)
        self.assertEqual(result.status, 'complete')
        self.assertEqual(len(result.preference_profile), 8)
        self.assertNotIn('overall', result.preference_profile)
        self.assertIn('Realistic', ' '.join(result.preference_profile.keys()))

        interest_scores = [
            score for score in result.dimension_scores.all()
            if score.scoring_kind == ScoringKind.INTEREST
        ]
        self.assertEqual(len(interest_scores), 6)
        for dimension_score in interest_scores:
            self.assertEqual(float(dimension_score.normalized_score), 75.0)

    def test_open_ended_results_are_pending_without_evaluator(self):
        attempt = new_attempt(self.user, 'creative-intelligence')
        for question in attempt.module.questions.filter(
            is_active=True,
            question_type=Question.QuestionType.LIKERT,
        ):
            answer(attempt, question, value=3)

        open_question = attempt.module.questions.filter(
            question_type=Question.QuestionType.OPEN_ENDED,
        ).first()
        answer(
            attempt,
            open_question,
            text='A concrete, feasible and novel proposal for this task.',
        )

        result = score_attempt(attempt)
        self.assertEqual(result.status, 'pending_evaluation')
        self.assertEqual(result.creative_evaluation['status'], 'pending')
        self.assertFalse(result.creative_evaluation['evaluator_configured'])

        open_scores = result.dimension_scores.filter(scoring_kind='open_ended')
        self.assertEqual(open_scores.count(), 3)
        for open_score in open_scores:
            self.assertEqual(open_score.status, 'pending_evaluation')
            self.assertIsNone(open_score.normalized_score)

    def test_scoring_is_deterministic(self):
        attempt = new_attempt(self.user, 'personality')
        for question in attempt.module.questions.filter(is_active=True):
            answer(attempt, question, value=5)

        first = score_attempt(attempt)
        first_scores = {
            score.name: str(score.normalized_score)
            for score in first.dimension_scores.all()
        }
        second = score_attempt(attempt)
        second_scores = {
            score.name: str(score.normalized_score)
            for score in second.dimension_scores.all()
        }
        self.assertEqual(first_scores, second_scores)
