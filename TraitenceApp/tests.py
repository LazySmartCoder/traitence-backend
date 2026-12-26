from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from . import chat_context, chat_tools
from .models import ChatSession, EQReport, IQReport, RIReport, UserProfile
from .scoring.archetypes import select_archetype_and_figure
from .scoring.explanations import generate_question_explanations
from .scoring.iq import compute_iq_scores, score_memory
from .scoring.reports import (
    IQ_INTERPRETATION_SCHEMA,
    _clean_friend_note,
    _friend_note_fallback,
    build_iq_interpretation,
    generate_iq_report,
    generate_module_report,
)


class ArchetypeIdentityTests(SimpleTestCase):
    @patch("TraitenceApp.scoring.archetypes.verify_wikipedia_page", return_value=None)
    @patch("TraitenceApp.scoring.archetypes._call_ai", return_value=None)
    def test_identities_always_returned_when_wikipedia_lookup_fails(self, _call_ai, _verify):
        result = {
            "domains": {
                "logical_reasoning": {"score": 80},
                "numerical_reasoning": {"score": 60},
            },
            "overall": {"weighted_cognitive_score": 75},
        }
        payload = select_archetype_and_figure("IQ", "Intelligence", [], {}, result)

        self.assertEqual(payload["archetype"]["name"], "The Logician")
        self.assertEqual(payload["archetype"]["image_query"], "Logic")
        self.assertEqual(payload["historical_figure"]["name"], "Alan Turing")
        self.assertEqual(payload["media_urls"]["archetype"]["name"], "The Logician")
        self.assertEqual(payload["media_urls"]["historical_figure"]["name"], "Alan Turing")


class IQScoringTests(SimpleTestCase):
    def test_scoring_uses_traitence_iq_without_iq_style_fields(self):
        questions = [
            {
                "number": 1,
                "domain": "numerical_reasoning",
                "difficulty": "easy",
                "weightage": 1,
                "answer": "2",
                "estimated_seconds": 20,
            }
        ]
        result = compute_iq_scores(questions, {"1": "2"})
        traitence_iq = result["traitence_iq"]

        self.assertNotIn("iq_estimate", result)
        self.assertTrue(all("iq_style_score" not in item for item in result["domains"].values()))
        self.assertEqual(result["overall"]["weighted_cognitive_score"], 100.0)
        self.assertEqual(traitence_iq["name"], "IQ by Traitence")
        self.assertEqual(traitence_iq["score"], 145.0)
        self.assertEqual(traitence_iq["scale_min"], 70.0)
        self.assertEqual(traitence_iq["scale_max"], 145.0)

    def test_memory_scoring_separates_retention_from_position(self):
        scored = score_memory("583714", "538714")

        self.assertEqual(scored["ordered_characters_retained"], 5)
        self.assertEqual(scored["correct_positions"], 4)
        self.assertEqual(scored["character_retention"], 83.33)
        self.assertEqual(scored["positional_accuracy"], 66.67)
        self.assertFalse(scored["exact_match"])

    def test_difficulty_denominator_includes_unanswered_items(self):
        questions = [
            {
                "number": 1,
                "domain": "numerical_reasoning",
                "difficulty": "easy",
                "weightage": 1,
                "answer": "2",
                "estimated_seconds": 20,
            },
            {
                "number": 2,
                "domain": "numerical_reasoning",
                "difficulty": "hard",
                "weightage": 2,
                "answer": "4",
                "estimated_seconds": 40,
            },
            {
                "number": 23,
                "domain": "memory_recall",
                "difficulty": "moderate",
                "weightage": 1,
                "answer": "583714",
                "question": "Recall the sequence shown before question 1",
                "memorize_before": {"text": "583714"},
            },
        ]
        result = compute_iq_scores(questions, {"1": "2", "23": "538714"})

        self.assertEqual(result["overall"]["answered"], 2)
        self.assertEqual(result["overall"]["correct"], 1)
        self.assertEqual(result["overall"]["answered_but_not_correct"], 1)
        self.assertEqual(result["overall"]["unanswered"], 1)
        hard = result["accuracy"]["difficulty_wise_accuracy"]["hard"]
        self.assertEqual(hard["correct"], 0)
        self.assertEqual(hard["unanswered"], 1)
        self.assertEqual(hard["accuracy_percent"], 0.0)


class IQAnalysisTests(SimpleTestCase):
    @patch("TraitenceApp.scoring.reports.chat_completion_json")
    def test_iq_report_ai_text_keeps_deterministic_scores(self, chat_completion_json):
        chat_completion_json.return_value = {
            "summary": "AI summary for this attempt.",
            "dimensions": [
                {
                    "domain": "logical_reasoning",
                    "meaning": "This domain reflects how you handled the item rules.",
                }
            ],
            "insights": [],
        }
        result = {
            "overall": {"weighted_cognitive_score": 72.5},
            "domains": {"logical_reasoning": {"label": "Logical reasoning", "score": 80}},
            "consistency": {"score": 70, "label": "Even profile across domains"},
            "memory": {"sequential_memory_score": 60},
            "per_question": [],
            "timing": {},
        }
        report = generate_iq_report("IQ", "Intelligence", [], {}, {}, result)
        self.assertEqual(report["summary"], "AI summary for this attempt.")
        self.assertEqual(report["dimensions"][0]["score"], 80.0)
        self.assertEqual(
            report["dimensions"][0]["meaning"],
            "This domain reflects how you handled the item rules.",
        )
        self.assertTrue(report["insights"])

    @patch("TraitenceApp.scoring.reports.chat_completion_json")
    def test_iq_interpretation_uses_ai_text_within_required_schema(self, chat_completion_json):
        def respond(messages, **_kwargs):
            prompt = messages[0]["content"]
            if "TRAITENCE — IQ ASSESSMENT RESULT INTERPRETATION ENGINE" in prompt:
                return {
                    "executive_summary": "AI interpretation of this attempt.",
                    "domain_analysis": {
                        "logical_reasoning": {
                            "interpretation": "AI domain interpretation.",
                            "relative_position": "Relative strength in this attempt.",
                        }
                    },
                    "cognitive_strengths": ["AI-derived strength"],
                }
            return {"summary": "AI report summary."}

        chat_completion_json.side_effect = respond
        result = {
            "engine": "traitence-iq-v1",
            "overall": {
                "weighted_cognitive_score": 72.5,
                "total_questions": 4,
                "cognitive_questions": 4,
                "answered": 4,
                "unanswered": 0,
                "correct": 3,
                "cognitive_correct": 3,
            },
            "domains": {
                "logical_reasoning": {
                    "label": "Logical reasoning",
                    "score": 80,
                    "earned_weight": 8,
                    "total_weight": 10,
                    "correct": 3,
                    "total_questions": 4,
                    "answered": 4,
                    "accuracy_percent": 75,
                }
            },
            "memory": {"exercises": [], "note": "Descriptive recall metrics."},
            "accuracy": {"difficulty_wise_accuracy": {}},
            "timing": {},
            "per_question": [],
        }
        report = generate_iq_report("IQ", "Intelligence", [], {}, {}, result)
        interpretation = report["interpretation"]

        self.assertEqual(set(interpretation), set(IQ_INTERPRETATION_SCHEMA))
        self.assertEqual(interpretation["report_title"], "Your Cognitive Performance Profile")
        self.assertEqual(interpretation["executive_summary"], "AI interpretation of this attempt.")
        self.assertEqual(
            interpretation["domain_analysis"]["logical_reasoning"]["interpretation"],
            "AI domain interpretation.",
        )
        self.assertEqual(interpretation["cognitive_strengths"], ["AI-derived strength"])
        self.assertIn("three recall tasks", interpretation["memory_analysis"].lower())
        self.assertEqual(report["dimensions"][0]["score"], 80.0)

    def test_iq_interpretation_fallback_stays_cautious_without_timing(self):
        interpretation = build_iq_interpretation(
            "Intelligence",
            {
                "overall": {"total_questions": 0, "answered": 0, "correct": 0, "unanswered": 0},
                "domains": {},
                "memory": {},
                "accuracy": {},
            },
            {},
        )

        self.assertEqual(set(interpretation), set(IQ_INTERPRETATION_SCHEMA))
        self.assertIn("no usable response-time data", interpretation["response_time_analysis"].lower())
        self.assertIn("three recall tasks", interpretation["memory_analysis"].lower())
        self.assertTrue(interpretation["interpretation_limitations"])

    @patch("TraitenceApp.scoring.explanations.chat_completion_json")
    def test_iq_explanations_use_ai_with_deterministic_fallback(self, chat_completion_json):
        chat_completion_json.return_value = {
            "explanations": [
                {
                    "number": 1,
                    "explanation": (
                        "The rule rewards tracking each step in the sequence and checking how "
                        "neighbouring terms relate before committing to an answer."
                    ),
                }
            ]
        }
        per_question = [
            {
                "number": 1,
                "question": "Which number comes next?",
                "user_answer": "5",
                "correct_answer": "7",
                "correct": True,
                "answered": True,
                "domain": "numerical_reasoning",
                "difficulty": "moderate",
            },
            {
                "number": 2,
                "question": "Which figure completes the pattern?",
                "user_answer": "A",
                "correct_answer": "B",
                "correct": False,
                "answered": True,
                "domain": "abstract_reasoning",
                "difficulty": "hard",
            },
        ]
        explanations = generate_question_explanations(per_question, "IQ", "Intelligence")
        self.assertIn("tracking each step", explanations["1"])
        self.assertIn("The correct answer is B", explanations["2"])


class FriendNoteTests(SimpleTestCase):
    def test_fallback_has_no_figures(self):
        note = _friend_note_fallback(
            "Ambition",
            {
                "dimensions": [
                    {"label": "Motivation continuity", "score": 55},
                    {"label": "Intrinsic motivation", "score": 40},
                ]
            },
        )
        self.assertNotRegex(note, r"\d")
        self.assertIn("Motivation continuity", note)

    def test_clean_note_rejects_figures(self):
        fallback = "A warm note."
        self.assertEqual(_clean_friend_note("Hello there, friend.", fallback), "Hello there, friend.")
        self.assertEqual(_clean_friend_note("You scored 55/100.", fallback), fallback)
        self.assertEqual(_clean_friend_note(None, fallback), fallback)

    @patch("TraitenceApp.scoring.reports.chat_completion_json")
    @patch("TraitenceApp.scoring.reports.load_module_definition")
    def test_module_report_uses_complete_ai_narrative(self, load_module_definition, chat_completion_json):
        note = "I saw how you leaned into what matters to you, and I was rooting for you the whole way."
        load_module_definition.return_value = {
            "module": "AM",
            "name": "Ambition",
            "parameters": [{"domain": "motivation_continuity", "label": "Motivation continuity"}],
            "insights": [
                {
                    "key": "continuity_pattern",
                    "label": "Goal continuity",
                    "domains": ["motivation_continuity"],
                    "interpretation": "Compare clear goals with continued effort.",
                }
            ],
        }
        ai_dimension = {
            "domain": "motivation_continuity",
            "meaning": "AI meaning.",
            "behavioral_tendencies": "AI tendencies.",
            "potential_blind_spots": "AI blind spots.",
            "professional_personal_implications": "AI implications.",
            "development_exercises": "AI exercise.",
        }
        chat_completion_json.return_value = {
            "summary": "AI summary.",
            "friend_note": note,
            "timing_note": "",
            "dimensions": [ai_dimension],
            "insights": [
                {
                    "key": "continuity_pattern",
                    "title": "AI pattern title",
                    "insight": "AI pattern interpretation.",
                    "action": "AI pattern action.",
                }
            ],
        }
        result = {"overall": {"score": 55}, "domains": {"motivation_continuity": {"score": 55}}}
        report = generate_module_report("AM", "Ambition", [], {}, {}, result)
        self.assertEqual(report["friend_note"], note)
        self.assertNotRegex(report["friend_note"], r"\d")
        self.assertEqual(report["dimensions"][0]["meaning"], "AI meaning.")
        self.assertEqual(report["dimensions"][0]["potential_blind_spots"], "AI blind spots.")
        self.assertEqual(report["insights"][0]["title"], "AI pattern title")
        self.assertEqual(report["insights"][0]["insight"], "AI pattern interpretation.")
        self.assertEqual(report["insights"][0]["action"], "AI pattern action.")
        self.assertEqual(report["model"], "gpt-6-luna")

    @patch("TraitenceApp.scoring.reports.chat_completion_json")
    @patch("TraitenceApp.scoring.reports.load_module_definition")
    def test_module_report_rejects_incomplete_ai_narrative(self, load_module_definition, chat_completion_json):
        load_module_definition.return_value = {
            "module": "AM",
            "name": "Ambition",
            "parameters": [{"domain": "motivation_continuity", "label": "Motivation continuity"}],
            "insights": [],
        }
        chat_completion_json.return_value = {
            "summary": "AI summary.",
            "friend_note": "You scored 55/100.",
            "timing_note": "",
        }
        result = {"overall": {"score": 55}, "domains": {"motivation_continuity": {"score": 55}}}
        with self.assertRaisesRegex(ValueError, "valid friend note"):
            generate_module_report("AM", "Ambition", [], {}, {}, result)

    @patch("TraitenceApp.scoring.reports.chat_completion_json")
    def test_iq_report_uses_ai_friend_note_without_figures(self, chat_completion_json):
        note = "I loved how you stayed curious even when the path wasn't obvious. That's a real strength, and you carried it with quiet grace."
        chat_completion_json.side_effect = [
            {"summary": "AI summary.", "friend_note": note},
            {"short_description": "Short."},
            {},
        ]
        result = {
            "overall": {"weighted_cognitive_score": 72.5},
            "domains": {"logical_reasoning": {"label": "Logical reasoning", "score": 80}},
            "consistency": {"score": 70, "label": "Even profile"},
            "memory": {"sequential_memory_score": 60},
            "per_question": [],
            "timing": {},
        }
        report = generate_iq_report("IQ", "Intelligence", [], {}, {}, result)
        self.assertEqual(report["friend_note"], note)
        self.assertNotRegex(report["friend_note"], r"\d")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ModuleAssessmentSubmissionTests(APITestCase):
    def test_module_submission_requires_email(self):
        response = self.client.post(
            "/api/assessments/submit/EQ/",
            {"answers": {"1": "Never"}},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    @patch("TraitenceApp.views_scoring.generate_short_description", return_value="")
    @patch("TraitenceApp.views_scoring.select_archetype_and_figure", return_value={})
    @patch("TraitenceApp.views_scoring.generate_preference_insights", return_value=[])
    @patch("TraitenceApp.views_scoring.generate_module_report")
    def test_module_submission_returns_result_without_storing_scores(
        self, generate_module_report, _insights, _archetype, _short_description
    ):
        generate_module_report.return_value = {}
        response = self.client.post(
            "/api/assessments/submit/EQ/",
            {
                "email": "assessment@example.com",
                "module_id": "EQ",
                "module_name": "Are You Emotionally Intelligent or Just Sensitive?",
                "answers": {"1": "Never"},
                "response_times": {"1": 4.2},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.data["score_id"])
        self.assertIn("result", response.data)
        self.assertIn("report_id", response.data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["assessment@example.com"])
        self.assertIn(response.data["report_uid"], mail.outbox[0].body)
        self.assertIn("/assessments/emotional-intelligence/results/", mail.outbox[0].body)

    @patch("TraitenceApp.scoring.archetypes.chat_completion_json", return_value=None)
    @patch("TraitenceApp.views_scoring.generate_question_explanations", return_value={})
    @patch("TraitenceApp.views_scoring.generate_iq_report")
    def test_iq_submission_is_listed_on_profile(
        self, generate_iq_report, _generate_explanations, _archetype_chat
    ):
        generate_iq_report.return_value = {
            "module": "IQ",
            "module_name": "Are You Actually Intelligent?",
            "summary": "AI summary",
            "short_description": "AI summary",
            "timing_note": "",
            "dimensions": [],
            "insights": [],
            "timing": {},
            "parameters": [],
            "insights_definition": [],
            "model": "test-model",
            "result": {},
        }
        response = self.client.post(
            "/api/assessments/iq/submit/",
            {
                "email": "iq@example.com",
                "module_id": "IQ",
                "module_name": "Are You Actually Intelligent?",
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
        self.assertIsNotNone(report.traitence_iq)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["iq@example.com"])
        self.assertIn(report.report_uid, mail.outbox[0].body)
        self.assertIn("/assessments/logical-reasoning/results/", mail.outbox[0].body)

        self.client.force_authenticate(user=get_user_model().objects.get(email="iq@example.com"))
        profile = self.client.get("/api/auth/me/")
        self.assertEqual(profile.status_code, 200)
        self.assertTrue(any(item["module_id"] == "IQ" for item in profile.data["completed"]))


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ReportPdfTests(APITestCase):
    @patch("TraitenceApp.views_scoring.generate_question_explanations", return_value={})
    @patch("TraitenceApp.views_scoring.generate_iq_report")
    def test_authenticated_user_can_download_designer_pdf(self, generate_iq_report, _explanations):
        generate_iq_report.return_value = {
            "module": "IQ",
            "module_name": "Are You Actually Intelligent?",
            "summary": "Your weighted cognitive score was 72/100.",
            "short_description": "A balanced cognitive profile.",
            "timing_note": "",
            "dimensions": [{"label": "Logical reasoning", "score": 72}],
            "insights": [],
            "timing": {},
            "parameters": [],
            "insights_definition": [],
            "model": "test-model",
            "result": {},
        }
        response = self.client.post(
            "/api/assessments/iq/submit/",
            {
                "email": "pdf@example.com",
                "module_id": "IQ",
                "module_name": "Are You Actually Intelligent?",
                "answers": {"1": "583714"},
                "response_times": {"1": 4.2},
                "memory_responses": {},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        report_uid = response.data["report_uid"]
        report_id = response.data["report_id"]

        self.assertEqual(self.client.get(f"/api/assessments/reports/uid/{report_uid}/pdf/").status_code, 401)

        self.client.force_authenticate(user=get_user_model().objects.get(email="pdf@example.com"))
        for path in (
            f"/api/assessments/reports/uid/{report_uid}/pdf/",
            f"/api/assessments/reports/id/{report_id}/pdf/",
        ):
            pdf = self.client.get(path)
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(pdf["Content-Type"], "application/pdf")
            self.assertIn("attachment;", pdf["Content-Disposition"])
            self.assertTrue(pdf.content.startswith(b"%PDF-"))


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
                "module_title": "Are You Emotionally Intelligent or Just Sensitive?",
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
        self.assertEqual(
            [item["report_uid"] for item in completed],
            [newer.report_uid, older.report_uid],
        )
        self.assertNotEqual(older.report_uid, newer.report_uid)


class ReportDetailTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="detail@example.com",
            email="detail@example.com",
            password="test-password",
        )
        self.profile = UserProfile.objects.create(user=self.user, email=self.user.email)
        self.older = EQReport.objects.create(
            user_profile=self.profile,
            report={
                "module_name": "Are You Emotionally Intelligent or Just Sensitive?",
                "dimensions": [{"key": "empathy", "label": "Empathy", "score": 44}],
                "result": {"domains": {"empathy": {"label": "Empathy", "score": 44}}, "per_question": []},
            },
            overall_score=44,
            completed_at=timezone.now() - timedelta(days=1),
        )
        self.newer = EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?", "dimensions": [], "result": {}},
            overall_score=88,
            completed_at=timezone.now(),
        )
        self.client.force_authenticate(user=self.user)

    def test_detail_by_uid_opens_the_clicked_attempt(self):
        response = self.client.get(f"/api/assessments/reports/uid/{self.older.report_uid}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["report_uid"], self.older.report_uid)
        self.assertEqual(response.data["report_id"], self.older.id)
        self.assertEqual(response.data["overall_score"], 44)
        self.assertEqual(response.data["dimensions"][0]["key"], "empathy")

    def test_detail_by_id_opens_the_clicked_attempt(self):
        response = self.client.get(f"/api/assessments/reports/id/{self.newer.id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["report_uid"], self.newer.report_uid)
        self.assertEqual(response.data["overall_score"], 88)

    def test_detail_is_scoped_to_the_authenticated_user(self):
        other_user = get_user_model().objects.create_user(
            username="other-detail@example.com",
            email="other-detail@example.com",
            password="test-password",
        )
        self.client.force_authenticate(user=other_user)

        response = self.client.get(f"/api/assessments/reports/uid/{self.older.report_uid}/")

        self.assertEqual(response.status_code, 404)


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
                "module_name": "Are You Emotionally Intelligent or Just Sensitive?",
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
                "module_name": "Are You Emotionally Intelligent or Just Sensitive?",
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
                "module_name": "Why Do Your Relationships Turn Out the Way They Do?",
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
        self.assertIn("Are You Emotionally Intelligent or Just Sensitive?", system)
        self.assertIn("LATEST SUMMARY", system)
        self.assertIn("I stay calm", system)
        self.assertIn('"overall_score": 80', system)
        self.assertIn('"overall_score": 60', system)
        self.assertNotIn("OLD SUMMARY TEXT", system)
        self.assertNotIn("I lose my temper", system)
        self.assertNotIn("RELATIONSHIP SUMMARY", system)
        self.assertNotIn("Secret relationship answer", system)
        self.assertNotIn("trust_building", system)
        self.assertIn("Why Do Your Relationships Turn Out the Way They Do?", system)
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?", "response_grounding": {}},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?", "secret": "OTHER USER DATA"},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?", "secret": "OTHER DATA"},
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
        self.assertIn("Are You Emotionally Intelligent or Just Sensitive?", unknown["valid_assessments"])

    @patch("TraitenceApp.views_chat._tool_plan")
    @patch("TraitenceApp.views_chat._ollama_reply", return_value="A warm reply")
    def test_chat_send_uses_tool_data(self, ollama_reply, tool_plan):
        EQReport.objects.create(
            user_profile=self.profile,
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
            report={"module_name": "Are You Emotionally Intelligent or Just Sensitive?"},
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
        self.assertIn("has not completed the Were You Born to Lead or Follow? assessment", system)
        self.assertIn("complete the Were You Born to Lead or Follow? assessment first", system)

    def test_final_messages_hide_codes_and_include_example_answers(self):
        EQReport.objects.create(
            user_profile=self.profile,
            report={
                "module": "EQ",
                "module_name": "Are You Emotionally Intelligent or Just Sensitive?",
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
        self.assertIn("Are You Emotionally Intelligent or Just Sensitive?", system)
        self.assertIn("I stay calm when criticised", system)
        self.assertIn("yes/no suitability question", system)
        self.assertIn("example answers", system)
        self.assertNotIn('"module_code"', system)
        self.assertNotIn('"module": "EQ"', system)

