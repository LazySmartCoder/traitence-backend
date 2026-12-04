import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from TraitenceApp.models import (
    AssessmentAttempt,
    AssessmentEntitlement,
    AssessmentModule,
    Question,
    QuestionResponse,
)
from TraitenceApp.services.importer import import_question_bank
from django.conf import settings

User = get_user_model()


def build_answers(module, *, correct=True, value=3):
    answers = []
    for question in module.questions.filter(is_active=True):
        if question.question_type == Question.QuestionType.MCQ:
            option = (
                question.options.get(is_correct=True)
                if correct
                else question.options.filter(is_correct=False).first()
            )
            answers.append({'question': question.id, 'option': option.id})
        elif question.question_type == Question.QuestionType.OPEN_ENDED:
            answers.append({
                'question': question.id,
                'text': 'A feasible, specific and original response.',
            })
        else:
            answers.append({'question': question.id, 'value': value})
    return answers


class AssessmentApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        import_question_bank(settings.ASSESSMENT_QUESTION_BANK_FILE)
        cls.user = User.objects.create_user('api-user', password='pass12345')
        cls.other = User.objects.create_user('other-user', password='pass12345')
        cls.staff = User.objects.create_user(
            'staff-user',
            password='pass12345',
            is_staff=True,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def start_attempt(self, slug):
        module = AssessmentModule.objects.get(slug=slug)
        response = self.client.post(f'/api/v1/modules/{slug}/start/')
        self.assertEqual(response.status_code, 201, response.data)
        return module, response.data['id']

    def test_modules_list_is_public_and_counts_20(self):
        anonymous = APIClient()
        response = anonymous.get('/api/v1/modules/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 20)

    def test_module_detail_exposes_metadata(self):
        response = self.client.get('/api/v1/modules/iq/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['slug'], 'iq')
        self.assertEqual(response.data['question_count'], 38)
        self.assertEqual(response.data['total_question_count'], 40)
        self.assertEqual(response.data['dimension_count'], 5)
        self.assertGreater(response.data['estimated_duration_minutes'], 0)

    def test_questions_do_not_expose_answer_keys(self):
        response = self.client.get('/api/v1/modules/iq/questions/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 38)
        for question in response.data['results']:
            self.assertNotIn('is_correct', json.dumps(question))
            for option in question['options']:
                self.assertNotIn('is_correct', option)

    def test_start_requires_authentication(self):
        anonymous = APIClient()
        response = anonymous.post('/api/v1/modules/iq/start/')
        self.assertIn(response.status_code, (401, 403))

    def test_token_authentication_endpoint(self):
        anonymous = APIClient()
        response = anonymous.post(
            '/api/v1/auth/token/',
            {'username': 'api-user', 'password': 'pass12345'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('token', response.data)

        token = response.data['token']
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(client.get('/api/v1/attempts/history/').status_code, 200)

    def test_start_and_progress(self):
        module, attempt_id = self.start_attempt('iq')
        response = self.client.get(f'/api/v1/attempts/{attempt_id}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'in_progress')
        self.assertEqual(
            response.data['total_question_count'],
            module.questions.filter(is_active=True).count(),
        )

    def test_single_answer_and_validation(self):
        module, attempt_id = self.start_attempt('iq')
        question = module.questions.filter(is_active=True).first()
        option = question.options.get(is_correct=True)
        other_question = module.questions.filter(is_active=True).exclude(
            id=question.id,
        ).first()

        response = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {'question': question.id, 'option': option.id},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['attempt']['answered_count'], 1)
        self.assertNotIn('is_correct', json.dumps(response.data['response']))

        invalid = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {
                'question': question.id,
                'option': other_question.options.first().id,
            },
            format='json',
        )
        self.assertEqual(invalid.status_code, 400)

        cross_question = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {
                'question': other_question.id,
                'option': question.options.first().id,
            },
            format='json',
        )
        self.assertEqual(cross_question.status_code, 400)

    def test_likert_value_validation(self):
        module, attempt_id = self.start_attempt('emotional-intelligence')
        question = module.questions.filter(is_active=True).first()

        invalid = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {'question': question.id, 'value': 6},
            format='json',
        )
        self.assertEqual(invalid.status_code, 400)

        missing = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {'question': question.id},
            format='json',
        )
        self.assertEqual(missing.status_code, 400)

    def test_bulk_answers(self):
        module, attempt_id = self.start_attempt('emotional-intelligence')
        answers = build_answers(module, value=3)
        response = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': answers},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['saved'], len(answers))

        duplicate = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': [answers[0], answers[0]]},
            format='json',
        )
        self.assertEqual(duplicate.status_code, 400)

    def test_submit_summary_entitlement_and_results(self):
        module, attempt_id = self.start_attempt('decision-making')
        answers = build_answers(module, correct=True, value=3)
        self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': answers},
            format='json',
        )

        submit = self.client.post(f'/api/v1/attempts/{attempt_id}/submit/')
        self.assertEqual(submit.status_code, 200, submit.data)
        self.assertTrue(submit.data['requires_entitlement'])
        self.assertNotIn('dimensions', submit.data)

        summary = self.client.get(f'/api/v1/attempts/{attempt_id}/summary/')
        self.assertEqual(summary.status_code, 200)
        self.assertIn('preview_dimensions', summary.data)

        blocked = self.client.get(f'/api/v1/attempts/{attempt_id}/results/')
        self.assertEqual(blocked.status_code, 402)
        self.assertTrue(blocked.data['requires_entitlement'])

        attempt = AssessmentAttempt.objects.get(id=attempt_id)
        AssessmentEntitlement.objects.create(
            attempt=attempt,
            user=self.user,
        )

        detailed = self.client.get(f'/api/v1/attempts/{attempt_id}/results/')
        self.assertEqual(detailed.status_code, 200, detailed.data)
        self.assertIn('dimensions', detailed.data)
        self.assertEqual(float(detailed.data['objective_percentage']), 100.0)
        self.assertNotIn('is_correct', json.dumps(detailed.data))

    def test_staff_can_view_detailed_results_without_entitlement(self):
        module, attempt_id = self.start_attempt('emotional-intelligence')
        answers = build_answers(module, value=3)
        self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': answers},
            format='json',
        )
        self.client.post(f'/api/v1/attempts/{attempt_id}/submit/')

        self.client.force_authenticate(user=self.staff)
        response = self.client.get(f'/api/v1/attempts/{attempt_id}/results/')
        self.assertEqual(response.status_code, 200)

    def test_duplicate_submit_is_prevented(self):
        module, attempt_id = self.start_attempt('emotional-intelligence')
        answers = build_answers(module, value=3)
        self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': answers},
            format='json',
        )
        first = self.client.post(f'/api/v1/attempts/{attempt_id}/submit/')
        self.assertEqual(first.status_code, 200)
        second = self.client.post(f'/api/v1/attempts/{attempt_id}/submit/')
        self.assertEqual(second.status_code, 409)

    def test_answers_rejected_after_submission(self):
        module, attempt_id = self.start_attempt('emotional-intelligence')
        answers = build_answers(module, value=3)
        self.client.post(
            f'/api/v1/attempts/{attempt_id}/answers/',
            {'answers': answers},
            format='json',
        )
        self.client.post(f'/api/v1/attempts/{attempt_id}/submit/')
        response = self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {'question': module.questions.first().id, 'value': 3},
            format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_attempt_ownership_is_enforced(self):
        module, attempt_id = self.start_attempt('iq')
        question = module.questions.filter(is_active=True).first()

        self.client.force_authenticate(user=self.other)
        self.assertEqual(
            self.client.get(f'/api/v1/attempts/{attempt_id}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f'/api/v1/attempts/{attempt_id}/answer/',
                {'question': question.id, 'value': 3},
                format='json',
            ).status_code,
            404,
        )

    def test_history_lists_user_attempts(self):
        self.start_attempt('iq')
        self.start_attempt('emotional-intelligence')
        response = self.client.get('/api/v1/attempts/history/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        slugs = {row['module']['slug'] for row in response.data['results']}
        self.assertEqual(slugs, {'iq', 'emotional-intelligence'})

        filtered = self.client.get('/api/v1/attempts/history/?module=iq')
        self.assertEqual(filtered.data['count'], 1)

    def test_delete_attempt_and_responses(self):
        module, attempt_id = self.start_attempt('iq')
        question = module.questions.filter(is_active=True).first()
        self.client.post(
            f'/api/v1/attempts/{attempt_id}/answer/',
            {
                'question': question.id,
                'option': question.options.get(is_correct=True).id,
            },
            format='json',
        )
        self.assertEqual(QuestionResponse.objects.count(), 1)

        response = self.client.delete(f'/api/v1/attempts/{attempt_id}/')
        self.assertEqual(response.status_code, 204)
        self.assertEqual(QuestionResponse.objects.count(), 0)
        self.assertEqual(
            self.client.get(f'/api/v1/attempts/{attempt_id}/').status_code,
            404,
        )

    def test_results_require_submission(self):
        module, attempt_id = self.start_attempt('iq')
        self.assertEqual(
            self.client.get(f'/api/v1/attempts/{attempt_id}/results/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/v1/attempts/{attempt_id}/summary/').status_code,
            404,
        )

    def test_openapi_schema_available(self):
        response = self.client.get('/api/schema/')
        self.assertEqual(response.status_code, 200)
