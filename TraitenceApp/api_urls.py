from django.urls import path

from .auth_views import request_otp, verify_otp
from .views_payments import (
    create_order,
    create_subscription,
    razorpay_webhook,
    score_purchase_status,
    verify_payment,
    verify_subscription,
)
from .views_question_bank import module_questions
from .views_scoring import get_iq_result, list_user_scores, profile_view, submit_iq_assessment, submit_module_assessment

urlpatterns = [
    path("auth/request-otp/", request_otp, name="request-otp"),
    path("auth/verify-otp/", verify_otp, name="verify-otp"),
    path("create-order/", create_order, name="create-order"),
    path("verify-payment/", verify_payment, name="verify-payment"),
    path("assessments/scores/<int:score_id>/purchase/", score_purchase_status, name="score-purchase-status"),
    path("create-subscription/", create_subscription, name="create-subscription"),
    path("verify-subscription/", verify_subscription, name="verify-subscription"),
    path("razorpay/webhook/", razorpay_webhook, name="razorpay-webhook"),
    path("assessments/iq/submit/", submit_iq_assessment, name="iq-submit"),
    path("assessments/submit/<str:module_name>/", submit_module_assessment, name="module-submit"),
    path("assessments/iq/results/<int:score_id>/", get_iq_result, name="iq-result"),
    path("assessments/scores/", list_user_scores, name="user-scores"),
    path("profile/", profile_view, name="profile"),
    path("<str:module_name>", module_questions, name="module-questions"),
]
