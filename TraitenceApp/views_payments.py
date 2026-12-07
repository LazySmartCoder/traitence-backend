from __future__ import annotations

import json

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import payments
from .views_scoring import _get_or_create_email_user


def _error(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> Response:
    return Response({'detail': message}, status=code)


def _email(request) -> str:
    value = request.data.get('email') if hasattr(request, 'data') else None
    return value.strip() if isinstance(value, str) else ''


def _module_notes(request) -> dict[str, str]:
    keys = ('module_slug', 'source_slug', 'module_title', 'module_id', 'score_id', 'plan')
    data = request.data if hasattr(request, 'data') else {}
    return {key: data.get(key) for key in keys if data.get(key) not in (None, '')}


@api_view(['POST'])
@permission_classes([AllowAny])
def create_subscription(request):
    email = _email(request)
    if not email or '@' not in email:
        return _error('A valid email is required.')

    try:
        subscription = payments.create_plus_subscription(email, _module_notes(request))
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc) or 'Could not create the subscription.', status.HTTP_502_BAD_GATEWAY)

    return Response(
        {
            'subscription_id': subscription.get('id'),
            'key_id': settings.RAZORPAY_KEY_ID,
            'amount': settings.PLUS_PRICE_PAISE,
            'currency': 'INR',
            'name': 'Traitence',
            'description': 'Traitence Plus \u2014 monthly subscription',
            'prefill': {'email': email},
            'short_url': subscription.get('short_url'),
        }
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def verify_subscription(request):
    data = request.data
    payment_id = data.get('razorpay_payment_id')
    subscription_id = data.get('razorpay_subscription_id')
    signature = data.get('razorpay_signature')

    if not payment_id or not subscription_id or not signature:
        return _error('Missing payment details.')

    if not payments.verify_subscription_signature(payment_id, subscription_id, signature):
        return Response(
            {'success': False, 'detail': 'Signature verification failed.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    email = None
    subscription_status = 'active'
    try:
        subscription = payments.fetch_subscription(subscription_id)
        notes = subscription.get('notes') or {}
        email = notes.get('email')
        subscription_status = subscription.get('status') or 'active'
    except Exception:  # noqa: BLE001
        pass

    if not email:
        email = _email(request) or None

    if email:
        user, err = _get_or_create_email_user(email)
        if not err and user is not None:
            profile = user.profile
            if not profile.subscribed:
                profile.subscribed = True
                profile.save(update_fields=['subscribed'])

    return Response(
        {
            'success': True,
            'email': email,
            'subscription_id': subscription_id,
            'status': subscription_status,
        }
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def create_order(request):
    email = _email(request)
    if not email or '@' not in email:
        return _error('A valid email is required.')

    notes = _module_notes(request)
    try:
        order = payments.create_report_order(email, notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc) or 'Could not create the order.', status.HTTP_502_BAD_GATEWAY)

    order_id = order.get('id')
    if not order_id:
        return _error('Payment service returned an invalid order.', status.HTTP_502_BAD_GATEWAY)

    data = request.data if hasattr(request, 'data') else {}
    description = data.get('module_title') or data.get('module_name') or 'Traitence report'
    return Response(
        {
            'order_id': order_id,
            'score_id': data.get('score_id'),
            'amount': settings.REPORT_PRICE_PAISE,
            'currency': 'INR',
            'key_id': settings.RAZORPAY_KEY_ID,
            'name': 'Traitence',
            'description': description,
            'prefill': {'email': email},
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def verify_payment(request):
    data = request.data
    payment_id = data.get('razorpay_payment_id')
    order_id = data.get('razorpay_order_id')
    signature = data.get('razorpay_signature')

    if not payment_id or not order_id or not signature:
        return _error('Missing payment details.')

    if not payments.verify_payment_signature(payment_id, order_id, signature):
        return Response(
            {'success': False, 'detail': 'Signature verification failed.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        payment = payments.fetch_payment(payment_id)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc) or 'Could not verify the payment status.', status.HTTP_502_BAD_GATEWAY)

    if (
        payment.get('order_id') != order_id
        or payment.get('amount') != settings.REPORT_PRICE_PAISE
        or payment.get('currency') != 'INR'
        or payment.get('status') != 'captured'
    ):
        return _error('The payment is not captured for this order.')

    return Response(
        {
            'success': True,
            'email': _email(request) or None,
            'module_id': data.get('module_id'),
            'score_id': data.get('score_id'),
        }
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def score_purchase_status(request, score_id: int):
    email = (request.query_params.get('email') or '').strip().lower()
    module_id = (request.query_params.get('module_id') or '').strip().upper()
    if not email or '@' not in email:
        return _error('A valid email is required.')
    if not module_id:
        return _error('module_id is required.')

    return Response(
        {
            'score_id': score_id,
            'purchased': False,
            'purchase_id': None,
            'email': email,
            'module_id': module_id,
            'paid_at': None,
        }
    )


@api_view(['POST'])
@permission_classes([AllowAny])
def razorpay_webhook(request):
    signature = request.headers.get('X-Razorpay-Signature', '')
    if not payments.verify_webhook_signature(request.body, signature):
        return _error('Invalid webhook signature.')

    try:
        event = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return _error('Invalid payload.')

    return Response({'received': True, 'event': event.get('event')})
