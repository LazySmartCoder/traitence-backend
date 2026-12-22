from django.urls import path

from .auth_views import (
    delete_account,
    logout,
    request_email_change,
    request_otp,
    verify_email_change,
    verify_otp,
)
from .views_chat import chat_send, chat_send_stream, chat_session_detail, chat_sessions
from .views_payments import (
    create_order,
    create_subscription,
    razorpay_webhook,
    score_purchase_status,
    verify_payment,
    verify_subscription,
)
from .views_question_bank import module_questions, module_questions_variant
from .views_scoring import (
    me_view,
    module_report_history,
    module_upvotes,
    profile_view,
    public_profile,
    rate_report,
    report_detail_by_id,
    report_detail_by_uid,
    regenerate_report_insights,
    submit_iq_assessment,
    submit_module_assessment,
)

urlpatterns = [
    path("auth/request-otp/", request_otp, name="request-otp"),
    path("auth/verify-otp/", verify_otp, name="verify-otp"),
    path("auth/logout/", logout, name="logout"),
    path("auth/delete-account/", delete_account, name="delete-account"),
    path("auth/change-email/request/", request_email_change, name="change-email-request"),
    path("auth/change-email/verify/", verify_email_change, name="change-email-verify"),
    path("auth/me/", me_view, name="auth-me"),
    path("create-order/", create_order, name="create-order"),
    path("verify-payment/", verify_payment, name="verify-payment"),
    path("assessments/scores/<int:score_id>/purchase/", score_purchase_status, name="score-purchase-status"),
    path("create-subscription/", create_subscription, name="create-subscription"),
    path("verify-subscription/", verify_subscription, name="verify-subscription"),
    path("razorpay/webhook/", razorpay_webhook, name="razorpay-webhook"),
    path("assessments/iq/submit/", submit_iq_assessment, name="iq-submit"),
    path("assessments/submit/<str:module_name>/", submit_module_assessment, name="module-submit"),
    path("assessments/upvotes/", module_upvotes, name="module-upvotes"),
    path("assessments/reports/uid/<str:report_uid>/", report_detail_by_uid, name="report-detail-uid"),
    path("assessments/reports/id/<int:report_id>/", report_detail_by_id, name="report-detail-id"),
    path("assessments/reports/<str:module_name>/history/", module_report_history, name="module-report-history"),
    path("assessments/reports/<int:report_id>/insights/", regenerate_report_insights, name="regenerate-report-insights"),
    path("assessments/reports/<int:report_id>/rate/", rate_report, name="rate-report"),
    path("profile/", profile_view, name="profile"),
    path("u/<str:username>/", public_profile, name="public-profile"),
    path("chat/sessions/", chat_sessions, name="chat-sessions"),
    path("chat/sessions/<int:session_id>/", chat_session_detail, name="chat-session-detail"),
    path("chat/sessions/<int:session_id>/messages/", chat_send, name="chat-send"),
    path("chat/sessions/<int:session_id>/messages/stream/", chat_send_stream, name="chat-send-stream"),
    path("assessments/<str:module_name>/variant/", module_questions_variant, name="module-questions-variant"),
    path("<str:module_name>", module_questions, name="module-questions"),
]
