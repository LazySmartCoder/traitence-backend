from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APITestCase

from .models import Purchase, UserScores


class ModuleAssessmentSubmissionTests(APITestCase):
    def test_module_submission_requires_email(self):
        response = self.client.post(
            "/api/assessments/submit/EQ/",
            {"answers": {"1": "Never"}},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(UserScores.objects.count(), 0)

    def test_module_submission_persists_answers_and_scores(self):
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
        score = UserScores.objects.get(id=response.data["score_id"])
        self.assertEqual(score.user.email, "assessment@example.com")
        self.assertEqual(score.module_id, "EQ")
        self.assertEqual(score.answers, {"1": "Never"})
        self.assertEqual(score.response_times, {"1": 4.2})
        self.assertEqual(score.scores, response.data["result"])


@override_settings(REPORT_PRICE_PAISE=2500, RAZORPAY_KEY_ID="test_key")
class ScorePurchaseTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="buyer@example.com",
            email="buyer@example.com",
            password="not-used",
        )
        self.score = UserScores.objects.create(
            user=self.user,
            module_id="EQ",
            module_name="Emotional Intelligence",
            scores={"overall": {"score": 75}},
            overall_score=75,
        )
        self.url = "/api/create-order/"
        self.payload = {
            "email": "buyer@example.com",
            "score_id": self.score.id,
            "module_id": "EQ",
            "module_title": "Emotional Intelligence",
        }

    @patch("TraitenceApp.views_payments.payments.create_report_order")
    def test_create_order_records_score_and_server_price(self, create_report_order):
        create_report_order.return_value = {"id": "order_eq_1"}

        response = self.client.post(self.url, self.payload, format="json")

        self.assertEqual(response.status_code, 201)
        purchase = Purchase.objects.get(razorpay_order_id="order_eq_1")
        self.assertEqual(purchase.score, self.score)
        self.assertEqual(purchase.amount_paise, 2500)
        self.assertEqual(purchase.status, Purchase.Status.CREATED)

    @patch("TraitenceApp.views_payments.payments.create_report_order")
    def test_paid_score_reuses_access_without_creating_an_order(self, create_report_order):
        Purchase.objects.create(
            score=self.score,
            razorpay_order_id="order_eq_paid",
            razorpay_payment_id="pay_eq_paid",
            amount_paise=2500,
            status=Purchase.Status.PAID,
        )

        response = self.client.post(self.url, self.payload, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["already_purchased"])
        create_report_order.assert_not_called()

    @patch("TraitenceApp.views_payments.payments.create_report_order")
    def test_create_order_rejects_a_different_email(self, create_report_order):
        response = self.client.post(
            self.url,
            {**self.payload, "email": "someone-else@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        create_report_order.assert_not_called()

    @patch("TraitenceApp.views_payments.payments.fetch_payment")
    @patch("TraitenceApp.views_payments.payments.verify_payment_signature", return_value=True)
    def test_payment_verification_marks_matching_purchase_as_paid(self, verify_signature, fetch_payment):
        purchase = Purchase.objects.create(
            score=self.score,
            razorpay_order_id="order_eq_verify",
            amount_paise=2500,
        )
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
                "razorpay_order_id": purchase.razorpay_order_id,
                "razorpay_payment_id": "pay_eq_verify",
                "razorpay_signature": "verified-signature",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, Purchase.Status.PAID)
        self.assertEqual(purchase.razorpay_payment_id, "pay_eq_verify")
        self.assertEqual(purchase.payment_method, "card")
        verify_signature.assert_called_once()

    @patch("TraitenceApp.views_payments.payments.fetch_payment")
    @patch("TraitenceApp.views_payments.payments.verify_payment_signature", return_value=True)
    def test_uncaptured_or_mismatched_payment_does_not_unlock_score(self, verify_signature, fetch_payment):
        purchase = Purchase.objects.create(
            score=self.score,
            razorpay_order_id="order_eq_wrong_amount",
            amount_paise=2500,
        )
        fetch_payment.return_value = {
            "id": "pay_eq_wrong_amount",
            "order_id": purchase.razorpay_order_id,
            "amount": 1,
            "currency": "INR",
            "status": "captured",
        }

        response = self.client.post(
            "/api/verify-payment/",
            {
                "razorpay_order_id": purchase.razorpay_order_id,
                "razorpay_payment_id": "pay_eq_wrong_amount",
                "razorpay_signature": "verified-signature",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, Purchase.Status.CREATED)

    def test_purchase_status_is_checked_for_the_score_owner(self):
        response = self.client.get(
            f"/api/assessments/scores/{self.score.id}/purchase/?email=buyer%40example.com&module_id=EQ"
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["purchased"])
