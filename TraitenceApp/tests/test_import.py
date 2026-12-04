import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase

from TraitenceApp.models import (
    AnswerOption,
    AssessmentDimension,
    AssessmentModule,
    Question,
    QuestionBankIssue,
    QuestionnaireVersion,
)
from TraitenceApp.services.importer import import_question_bank


def run_import():
    report_path = Path(tempfile.gettempdir()) / 'traitence_import_report.json'
    call_command('import_question_bank', report=str(report_path))
    return report_path


class QuestionBankImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        run_import()

    def test_all_modules_and_questions_imported(self):
        self.assertEqual(AssessmentModule.objects.count(), 20)
        self.assertEqual(Question.objects.count(), 605)
        self.assertEqual(Question.objects.filter(is_active=True).count(), 603)
        self.assertEqual(AnswerOption.objects.count(), 2891)

    def test_expected_question_counts_per_module(self):
        expected = {
            'iq': 40,
            'emotional-intelligence': 30,
            'social-intelligence': 25,
            'creative-intelligence': 25,
            'decision-making': 25,
            'psychological-profile': 40,
            'personality': 50,
            'behavioural': 30,
            'character': 30,
            'dark-personality': 30,
            'mental-resilience': 25,
            'stress-management': 25,
            'discipline': 25,
            'confidence': 25,
            'focus-attention': 25,
            'relationship-intelligence': 30,
            'leadership': 30,
            'entrepreneurial-mindset': 30,
            'ambition-motivation': 25,
            'career-life': 40,
        }
        actual = {
            module.slug: module.questions.count()
            for module in AssessmentModule.objects.all()
        }
        self.assertEqual(actual, expected)
        self.assertEqual(sum(actual.values()), 605)

    def test_question_wording_and_options_preserved(self):
        question = Question.objects.get(code='iq-1')
        self.assertEqual(
            question.text,
            'What comes next: 3, 8, 15, 24, 35?',
        )
        self.assertEqual(
            list(question.options.values_list('text', flat=True)),
            ['46', '48', '50', '52'],
        )
        self.assertTrue(
            question.options.get(text='48').is_correct,
        )

    def test_reverse_markers_become_flags(self):
        question = Question.objects.get(code='emotional-intelligence-4')
        self.assertTrue(question.is_reverse_scored)
        self.assertNotIn('(R)', question.text)

    def test_open_ended_and_preference_classification(self):
        open_ended = Question.objects.get(code='creative-intelligence-11')
        self.assertEqual(open_ended.question_type, Question.QuestionType.OPEN_ENDED)
        self.assertEqual(open_ended.options.count(), 0)

        preference = Question.objects.get(code='career-life-31')
        self.assertEqual(preference.question_type, Question.QuestionType.PREFERENCE)
        self.assertTrue(preference.is_preference)

        interest_dimension = AssessmentDimension.objects.get(
            module__slug='career-life',
            order=1,
        )
        self.assertEqual(interest_dimension.scoring_kind, 'interest')

    def test_ambiguous_items_excluded_but_retained(self):
        for code in ['iq-11', 'iq-16']:
            question = Question.objects.get(code=code)
            self.assertFalse(question.is_active)
            self.assertTrue(question.is_excluded)
            self.assertTrue(question.exclusion_reason)

        codes = set(
            QuestionBankIssue.objects.values_list('code', flat=True),
        )
        self.assertIn('excluded_pending_revision', codes)
        self.assertIn('objective_key_fuzzy_match', codes)

        fuzzy = QuestionBankIssue.objects.get(code='objective_key_fuzzy_match')
        self.assertEqual(fuzzy.question.code, 'iq-14')

    def test_version_metadata(self):
        version = QuestionnaireVersion.objects.get(code='1.0')
        self.assertEqual(version.total_modules, 20)
        self.assertEqual(version.total_questions, 605)
        self.assertTrue(version.source_checksum)

    def test_import_is_idempotent(self):
        report = import_question_bank(settings.ASSESSMENT_QUESTION_BANK_FILE)
        self.assertEqual(report['questions_created'], 0)
        self.assertEqual(report['questions_total'], 605)
        self.assertEqual(Question.objects.count(), 605)
        self.assertEqual(AssessmentModule.objects.count(), 20)
        self.assertEqual(AnswerOption.objects.count(), 2891)
