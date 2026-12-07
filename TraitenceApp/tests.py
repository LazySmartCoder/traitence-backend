from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import EQReport, UserProfile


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


@override_settings(REPORT_PRICE_PAISE=2500, RAZORPAY_KEY_ID="test_key")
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
        self.assertEqual(response.data["amount"], 2500)
        create_report_order.assert_called_once()

    @patch("TraitenceApp.views_payments.payments.fetch_payment")
    @patch("TraitenceApp.views_payments.payments.verify_payment_signature", return_value=True)
    def test_payment_verification_accepts_captured_payment(self, verify_signature, fetch_payment):
        fetch_payment.return_value = {
            "id": "pay_eq_verify",
            "order_id": "order_eq_verify",
            "amount": 2500,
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
        response = self.client.post(
            "/api/profile/",
            {"email": "alice@example.com", "username": "alice", "name": "Alice"},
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
        self.client.post(
            "/api/profile/",
            {"email": "one@example.com", "username": "taken"},
            format="json",
        )

        response = self.client.post(
            "/api/profile/",
            {"email": "two@example.com", "username": "taken"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_username_is_rejected(self):
        response = self.client.post(
            "/api/profile/",
            {"email": "bob@example.com", "username": "no spaces"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

    def test_unknown_public_profile_returns_404(self):
        response = self.client.get("/api/u/missing/")

        self.assertEqual(response.status_code, 404)
