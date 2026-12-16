from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from . import chat_context, chat_tools
from .models import ChatSession, EQReport, IQReport, RIReport, UserProfile


class ModuleAssessmentSubmissionTests(APITestCase):
    def test_module_submission_requires_email(self):
        response = self.client.post(
            "/api/assessments/submit/EQ/",
            {"answers": {"1": "Never"}},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    @patch("TraitenceApp.views_scoring.generate_module_report")
    def test_module_submission_returns_result_without_storing_scores(self, generate_module_report):
        generate_module_report.return_value = {}
        response = self.client.post(
            "/api/assessments/submit/EQ/",
            {
                "email": "assessment@example.com",
                "module_id": "EQ",
                "module_name": "Emotional Intelligence",
                "answers": {"1": "Never"},
                "response_times": {"1": 4.2},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.data["score_id"])
        self.assertIn("result", response.data)
        self.assertIn("report_id", response.data)

    @patch("TraitenceApp.views_scoring.generate_question_explanations", return_value={})
    def test_iq_submission_is_listed_on_profile(self, _generate_explanations):
        response = self.client.post(
            "/api/assessments/iq/submit/",
            {
                "email": "iq@example.com",
                "module_id": "IQ",
                "module_name": "Intelligence Quotient",
                "answers": {"1": "583714"},
                "response_times": {"1": 4.2},
                "memory_responses": {},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNotNone(response.data["report_id"])
        self.assertEqual(IQReport.objects.count(), 1)
        self.assertTrue(response.data["report"].get("archetype"))
        self.assertTrue(response.data["report"]["archetype"].get("image_query"))
        self.assertTrue(response.data["report"].get("historical_figure"))
        report = IQReport.objects.first()
        self.assertTrue(report.archetype)
        self.assertTrue(report.historical_figure)

        self.client.force_authenticate(user=get_user_model().objects.get(email="iq@example.com"))
        profile = self.client.get("/api/auth/me/")
        self.assertEqual(profile.status_code, 200)
        self.assertTrue(any(item["module_id"] == "IQ" for item in profile.data["completed"]))


@override_settings(REPORT_PRICE_PAISE=2900, RAZORPAY_KEY_ID="test_key")
class PaymentFlowTests(APITestCase):
    @patch("TraitenceApp.views_payments.payments.create_report_order")
    def test_create_order_returns_razorpay_order_without_persisting(self, create_report_order):
        create_report_order.return_value = {"id": "order_eq_1"}

        response = self.client.post(
            "/api/create-order/",
            {
                "email": "buyer@example.com",
                "module_id": "EQ",
                "module_title": "Emotional Intelligence",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["order_id"], "order_eq_1")
        self.assertEqual(response.data["amount"], 2900)
        create_report_order.assert_called_once()

    @patch("TraitenceApp.views_payments.payments.fetch_payment")
    @patch("TraitenceApp.views_payments.payments.verify_payment_signature", return_value=True)
    def test_payment_verification_accepts_captured_payment(self, verify_signature, fetch_payment):
        fetch_payment.return_value = {
            "id": "pay_eq_verify",
            "order_id": "order_eq_verify",
            "amount": 2900,
            "currency": "INR",
            "status": "captured",
            "method": "card",
        }

        response = self.client.post(
            "/api/verify-payment/",
            {
                "razorpay_order_id": "order_eq_verify",
                "razorpay_payment_id": "pay_eq_verify",
                "razorpay_signature": "verified-signature",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["success"])
        verify_signature.assert_called_once()

    @patch("TraitenceApp.views_payments.payments.fetch_payment")
    @patch("TraitenceApp.views_payments.payments.verify_payment_signature", return_value=True)
    def test_payment_verification_rejects_mismatched_amount(self, verify_signature, fetch_payment):
        fetch_payment.return_value = {
            "id": "pay_eq_wrong_amount",
            "order_id": "order_eq_wrong_amount",
            "amount": 1,
            "currency": "INR",
            "status": "captured",
        }

        response = self.client.post(
            "/api/verify-payment/",
            {
                "razorpay_order_id": "order_eq_wrong_amount",
                "razorpay_payment_id": "pay_eq_wrong_amount",
                "razorpay_signature": "verified-signature",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_purchase_status_reports_not_purchased(self):
        response = self.client.get(
            "/api/assessments/scores/1/purchase/?email=buyer%40example.com&module_id=EQ"
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["purchased"])


class PublicProfileTests(APITestCase):
    def test_profile_username_update_and_public_view(self):
        user = get_user_model().objects.create_user(
            username="alice-auth",
            email="alice@example.com",
            password="test-password",
        )
        self.client.force_authenticate(user=user)
        response = self.client.post(
            "/api/profile/",
            {"username": "alice", "name": "Alice"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["username"], "alice")

        profile = UserProfile.objects.get(username="alice")
        EQReport.objects.create(
            user_profile=profile,
            report={"module_name": "Emotional Intelligence"},
            summary="A short summary.",
            overall_score=72,
            completed_at=timezone.now(),
        )

        public = self.client.get("/api/u/alice/")

        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.data["name"], "Alice")
        self.assertEqual(len(public.data["completed"]), 1)
        self.assertEqual(public.data["completed"][0]["module_id"], "EQ")

    def test_username_must_be_unique(self):
        first = get_user_model().objects.create_user(
            username="one-auth",
            email="one@example.com",
            password="test-password",
        )
        self.client.force_authenticate(user=first)
        self.client.post(
            "/api/profile/",
            {"username": "taken"},
            format="json",
        )

        second = get_user_model().objects.create_user(
            username="two-auth",
            email="two@example.com",
            password="test-password",
        )
        self.client.force_authenticate(user=second)
        response = self.client.post(
            "/api/profile/",
            {"username": "taken"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_username_is_rejected(self):
        user = get_user_model().objects.create_user(
            username="bob-auth",
            email="bob@example.com",
            password="test-password",
        )
        self.client.force_authenticate(user=user)
        response = self.client.post(
            "/api/profile/",
            {"username": "no spaces"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_unknown_public_profile_returns_404(self):
        response = self.client.get("/api/u/missing/")

        self.assertEqual(response.status_code, 404)


class AuthenticatedProfileAttemptsTests(APITestCase):
    def test_profile_includes_every_attempt_in_newest_first_order(self):
        user = get_user_model().objects.create_user(
            username="attempts@example.com",
            email="attempts@example.com",
            password="test-password",
        )
        profile = UserProfile.objects.create(user=user, email=user.email)
        now = timezone.now()
        older = EQReport.objects.create(
            user_profile=profile,
            report={"module_name": "Emotional Intelligence"},
            overall_score=61,
            completed_at=now - timedelta(days=1),
            archetype={
                "name": "The Empath",
                "image_url": "https://example.com/archetype.webp",
            },
            historical_figure={
                "name": "Jane Goodall",
                "role": "Primatologist",
                "image_url": "https://example.com/historical.webp",
            },
        )
        newer = EQReport.objects.create(
            user_profile=profile,
            report={"module_name": "Emotional Intelligence"},
            overall_score=78,
            completed_at=now,
        )
        self.client.force_authenticate(user=user)

        response = self.client.get("/api/auth/me/")

        self.assertEqual(response.status_code, 200)
        completed = response.data["completed"]
        self.assertEqual([item["report_id"] for item in completed], [newer.id, older.id])
        profile_item = next(item for item in completed if item["report_id"] == older.id)
        self.assertEqual(
            profile_item["historical_figure"]["image_url"],
            "https://example.com/historical.webp",
        )


class TraitenceAIChatContextTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="chat@example.com",
            email="chat@example.com",
            password="test-password",
        )
        self.profile = UserProfile.objects.create(user=self.user, email=self.user.email)
        self.session = ChatSession.objects.create(user=self.user)
        self.client.force_authenticate(user=self.user)

    def test_system_prompt_is_the_short_instruction(self):
        self.assertTrue(chat_context.SYSTEM_PROMPT.startswith("You are TraitenceAI, a very friendly"))
        self.assertIn("brotherly or sisterly AI companion", chat_context.SYSTEM_PROMPT)
        self.assertIn("without blindly agreeing with the user", chat_context.SYSTEM_PROMPT)

    def test_detect_module_from_message(self):
        cases = {
            "Should I stay in this relationship?": "RI",
            "What is my core personality?": "PA",
            "Help me with my EQ": "EQ",
            "Which career path fits me?": "CLO",
            "How do I become a better leader?": "LP",
            "I feel stressed all the time": "SM",
        }
        for message, expected in cases.items():
            self.assertEqual(chat_context.detect_module(message), expected, message)
        self.assertIsNone(chat_context.detect_module("hello there"))

    def test_module_is_maintained_until_topic_changes(self):
        self.session.module_code = "RI"
        self.session.save()

        _, active = chat_context.build_chat_messages(self.user, self.session, "thanks, that helps")
        self.assertEqual(active, "RI")

        _, active = chat_context.build_chat_messages(self.user, self.session, "Actually, what about my career?")
        self.assertEqual(active, "CLO")

    def test_latest_module_full_data_and_history_scores_only(self):
        now = timezone.now()
        EQReport.objects.create(
            user_profile=self.profile,
            report={
                "module_name": "Emotional Intelligence",
                "dimensions": [{"domain": "empathy", "score": 80}],
                "insights": [{"label": "Latest insight"}],
                "response_grounding": {"domain_stats": {"empathy": {"examples": ["I stay calm"]}}},
            },
            summary="LATEST SUMMARY",
            overall_score=80,
            completed_at=now,
        )
        EQReport.objects.create(
            user_profile=self.profile,
            report={
                "module_name": "Emotional Intelligence",
                "dimensions": [{"domain": "empathy", "score": 20}],
                "response_grounding": {"domain_stats": {"empathy": {"examples": ["I lose my temper"]}}},
            },
            summary="OLD SUMMARY TEXT",
            overall_score=60,
            completed_at=now - timedelta(days=10),
        )
        RIReport.objects.create(
            user_profile=self.profile,
            report={
                "module_name": "Relationship Intelligence",
                "response_grounding": {"domain_stats": {"trust_building": {"examples": ["Secret relationship answer"]}}},
            },
            summary="RELATIONSHIP SUMMARY",
            overall_score=99,
            completed_at=now,
        )

        self.session.module_code = "EQ"
        self.session.save()
        messages, active = chat_context.build_chat_messages(
            self.user, self.session, "I want to understand my emotional intelligence better"
        )

        self.assertEqual(active, "EQ")
        system = messages[0]["content"]
        self.assertIn("Emotional Intelligence", system)
        self.assertIn("LATEST SUMMARY", system)
        self.assertIn("I stay calm", system)
        self.assertIn('"overall_score": 80', system)
        self.assertIn('"overall_score": 60', system)
        self.assertNotIn("OLD SUMMARY TEXT", system)
        self.assertNotIn("I lose my temper", system)
        self.assertNotIn("RELATIONSHIP SUMMARY", system)
        self.assertNotIn("Secret relationship answer", system)
        self.assertNotIn("trust_building", system)
        self.assertIn("Relationship Intelligence", system)
        self.assertNotIn('"module_code"', system)
        self.assertNotIn('"module": "EQ"', system)
        self.assertNotIn('"module": "RI"', system)
        self.assertIn("yes/no suitability question", system)

    def test_no_completed_assessment_is_not_fabricated(self):
        self.session.module_code = "EQ"
        self.session.save()

        messages, active = chat_context.build_chat_messages(
            self.user, self.session, "tell me about my emotional intelligence"
        )

        self.assertEqual(active, "EQ")
        system = messages[0]["content"]
        self.assertIn("has not completed", system)
        self.assertNotIn('"overall_score"', system)

    @patch("TraitenceApp.views_chat._tool_plan", return_value='{"tool": "final"}')
    @patch("TraitenceApp.views_chat._ollama_reply", return_value="A warm reply")
    def test_chat_send_end_to_end(self, ollama_reply, tool_plan):
        EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Emotional Intelligence", "response_grounding": {}},
            summary="My summary",
            overall_score=72,
            completed_at=timezone.now(),
        )
        other_user = get_user_model().objects.create_user(
            username="other@example.com", email="other@example.com", password="test-password"
        )
        other_profile = UserProfile.objects.create(user=other_user, email=other_user.email)
        EQReport.objects.create(
            user_profile=other_profile,
            report={"module_name": "Emotional Intelligence", "secret": "OTHER USER DATA"},
            summary="Other summary",
            overall_score=91,
            completed_at=timezone.now(),
        )

        response = self.client.post(
            f"/api/chat/sessions/{self.session.id}/messages/",
            {"content": "How can I improve my emotional intelligence?"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.session.refresh_from_db()
        self.assertEqual(self.session.module_code, "EQ")

        passed_messages = ollama_reply.call_args.args[0]
        self.assertEqual(passed_messages[0]["role"], "system")
        self.assertIn(chat_context.SYSTEM_PROMPT, passed_messages[0]["content"])
        self.assertIn("My summary", passed_messages[0]["content"])
        self.assertNotIn("OTHER USER DATA", passed_messages[0]["content"])
        self.assertEqual(passed_messages[-1], {"role": "user", "content": "How can I improve my emotional intelligence?"})

    def test_parse_tool_request(self):
        self.assertEqual(chat_tools.parse_tool_request('{"tool": "final"}'), {"tool": "final"})
        self.assertEqual(
            chat_tools.parse_tool_request(
                '```json\n{"tool": "get_assessment", "module_code": "eq"}\n```'
            ),
            {"tool": "get_assessment", "module_code": "eq"},
        )
        self.assertIsNone(chat_tools.parse_tool_request("just chatting"))
        self.assertIsNone(chat_tools.parse_tool_request('{"tool": "drop_table"}'))

    def test_execute_tool_is_scoped_to_user(self):
        EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Emotional Intelligence"},
            summary="Mine",
            overall_score=72,
            completed_at=timezone.now(),
        )
        other_user = get_user_model().objects.create_user(
            username="toolother@example.com", email="toolother@example.com", password="test-password"
        )
        other_profile = UserProfile.objects.create(user=other_user, email=other_user.email)
        EQReport.objects.create(
            user_profile=other_profile,
            report={"module_name": "Emotional Intelligence", "secret": "OTHER DATA"},
            summary="Theirs",
            overall_score=91,
            completed_at=timezone.now(),
        )

        result = chat_tools.execute_tool("get_assessment", {"module_code": "EQ"}, self.profile)
        self.assertEqual(result["latest"]["overall_score"], 72)
        self.assertNotIn("OTHER DATA", str(result))

        catalog = chat_tools.execute_tool("list_completed_assessments", {}, self.profile)
        self.assertEqual([item["module_code"] for item in catalog["completed_assessments"]], ["EQ"])

        unknown = chat_tools.execute_tool("get_assessment", {"module_code": "XX"}, self.profile)
        self.assertIn("error", unknown)
        self.assertIn("Emotional Intelligence", unknown["valid_assessments"])

    @patch("TraitenceApp.views_chat._tool_plan")
    @patch("TraitenceApp.views_chat._ollama_reply", return_value="A warm reply")
    def test_chat_send_uses_tool_data(self, ollama_reply, tool_plan):
        EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Emotional Intelligence"},
            summary="My summary",
            overall_score=72,
            completed_at=timezone.now(),
        )
        tool_plan.side_effect = [
            '{"tool": "get_assessment", "module_code": "EQ", "include_history": true}',
            '{"tool": "final"}',
        ]

        response = self.client.post(
            f"/api/chat/sessions/{self.session.id}/messages/",
            {"content": "How can I improve my emotional intelligence?"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(tool_plan.call_count, 2)
        system = ollama_reply.call_args.args[0][0]["content"]
        self.assertIn('"tool": "get_assessment"', system)
        self.assertIn("My summary", system)

    @patch("TraitenceApp.views_chat._tool_plan")
    @patch("TraitenceApp.views_chat._ollama_reply", return_value="A warm reply")
    def test_planning_skipped_without_assessments(self, ollama_reply, tool_plan):
        self.client.post(
            f"/api/chat/sessions/{self.session.id}/messages/",
            {"content": "How can I improve my emotional intelligence?"},
            format="json",
        )

        tool_plan.assert_not_called()

    @patch("TraitenceApp.views_chat._tool_plan")
    @patch("TraitenceApp.views_chat._ollama_reply", return_value="A warm reply")
    def test_planning_skipped_for_acknowledgement(self, ollama_reply, tool_plan):
        EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Emotional Intelligence"},
            summary="My summary",
            overall_score=72,
            completed_at=timezone.now(),
        )

        response = self.client.post(
            f"/api/chat/sessions/{self.session.id}/messages/",
            {"content": "Thanks!"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        tool_plan.assert_not_called()
        ollama_reply.assert_called_once()

    def test_uncompleted_assessment_asks_user_to_take_it(self):
        self.session.module_code = "LP"
        self.session.save()

        messages, active = chat_context.build_chat_messages(
            self.user, self.session, "Can I be a leader?"
        )

        self.assertEqual(active, "LP")
        system = messages[0]["content"]
        self.assertIn("has not completed the Leadership Potential assessment", system)
        self.assertIn("complete the Leadership Potential assessment first", system)

    def test_final_messages_hide_codes_and_include_example_answers(self):
        EQReport.objects.create(
            user_profile=self.profile,
            report={
                "module": "EQ",
                "module_name": "Emotional Intelligence",
                "dimensions": [{"domain": "empathy", "score": 80}],
                "response_grounding": {
                    "domain_stats": {
                        "empathy": {"label": "Empathy", "examples": ["I stay calm when criticised"]}
                    }
                },
            },
            summary="My summary",
            overall_score=72,
            completed_at=timezone.now(),
        )
        tool_results = [
            {
                "tool": "get_assessment",
                "arguments": {"module_code": "EQ"},
                "result": chat_tools.execute_tool(
                    "get_assessment", {"module_code": "EQ"}, self.profile
                ),
            }
        ]

        messages = chat_context.build_final_messages(
            self.user, self.session, "Am I good at handling my emotions?", "EQ", tool_results
        )

        system = messages[0]["content"]
        self.assertIn("Emotional Intelligence", system)
        self.assertIn("I stay calm when criticised", system)
        self.assertIn("yes/no suitability question", system)
        self.assertIn("example answers", system)
        self.assertNotIn('"module_code"', system)
        self.assertNotIn('"module": "EQ"', system)

