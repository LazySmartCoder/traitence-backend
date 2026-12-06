from __future__ import annotations

import json

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import payments
from .models import Purchase, UserScores


def _error(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> Response:
    return Response({'detail': message}, status=code)


def _email(request) -> str:
    value = request.data.get('email') if hasattr(request, 'data') else None
    return value.strip() if isinstance(value, str) else ''


def _module_notes(request) -> dict[str, str]:
    keys = ('module_slug', 'source_slug', 'module_title')
    data = request.data if hasattr(request, 'data') else {}
    return {key: data.get(key) for key in keys if data.get(key)}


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
            'description': 'Traitence Plus — monthly subscription',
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

    try:
        score_id = int(request.data.get('score_id'))
    except (TypeError, ValueError):
        return _error('A valid score_id is required.')

    try:
        score = UserScores.objects.select_related('user').get(id=score_id)
    except UserScores.DoesNotExist:
        return _error('Assessment score not found.', status.HTTP_404_NOT_FOUND)

    if score.user.email.lower() != email.lower():
        return _error('This score does not belong to the supplied email.', status.HTTP_403_FORBIDDEN)

    module_id = request.data.get('module_id')
    if not module_id or str(module_id).strip().upper() != score.module_id.upper():
        return _error('The requested module does not match this score.')

    existing_purchase = Purchase.objects.filter(score=score, status=Purchase.Status.PAID).first()
    if existing_purchase:
        return Response(
            {
                'success': True,
                'already_purchased': True,
                'purchase_id': existing_purchase.id,
                'score_id': score.id,
                'email': score.user.email,
            }
        )

    pending_purchase = Purchase.objects.filter(score=score, status=Purchase.Status.CREATED).first()
    if pending_purchase:
        return Response(
            {
                'order_id': pending_purchase.razorpay_order_id,
                'purchase_id': pending_purchase.id,
                'score_id': score.id,
                'amount': pending_purchase.amount_paise,
                'currency': pending_purchase.currency,
                'key_id': settings.RAZORPAY_KEY_ID,
                'name': 'Traitence',
                'description': score.module_name or request.data.get('module_title') or 'Traitence report',
                'prefill': {'email': score.user.email},
            }
        )

    try:
        notes = _module_notes(request)
        notes['score_id'] = str(score.id)
        order = payments.create_report_order(score.user.email, notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc) or 'Could not create the order.', status.HTTP_502_BAD_GATEWAY)

    order_id = order.get('id')
    if not order_id:
        return _error('Payment service returned an invalid order.', status.HTTP_502_BAD_GATEWAY)

    purchase = Purchase.objects.create(
        score=score,
        razorpay_order_id=order_id,
        amount_paise=settings.REPORT_PRICE_PAISE,
        currency='INR',
    )
    return Response(
        {
            'order_id': order.get('id'),
            'purchase_id': purchase.id,
            'score_id': score.id,
            'amount': settings.REPORT_PRICE_PAISE,
            'currency': 'INR',
            'key_id': settings.RAZORPAY_KEY_ID,
            'name': 'Traitence',
            'description': score.module_name or request.data.get('module_title') or 'Traitence report',
            'prefill': {'email': score.user.email},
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

    try:
        purchase = Purchase.objects.select_related('score__user').get(razorpay_order_id=order_id)
    except Purchase.DoesNotExist:
        return _error('Purchase order not found.', status.HTTP_404_NOT_FOUND)

    if purchase.status == Purchase.Status.PAID:
        if purchase.razorpay_payment_id != payment_id:
            return _error('This purchase has already been completed.', status.HTTP_409_CONFLICT)
        return Response(
            {
                'success': True,
                'purchase_id': purchase.id,
                'score_id': purchase.score_id,
                'email': purchase.score.user.email,
                'module_id': purchase.score.module_id,
            }
        )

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
        or payment.get('amount') != purchase.amount_paise
        or payment.get('currency') != purchase.currency
        or payment.get('status') != 'captured'
    ):
        if payment.get('status') == 'failed':
            purchase.status = Purchase.Status.FAILED
            purchase.save(update_fields=['status', 'updated_at'])
        return _error('The payment is not captured for this purchase order.', status.HTTP_400_BAD_REQUEST)

    purchase.razorpay_payment_id = payment_id
    purchase.payment_method = payment.get('method') or ''
    purchase.status = Purchase.Status.PAID
    purchase.paid_at = timezone.now()
    purchase.save(
        update_fields=[
            'razorpay_payment_id',
            'payment_method',
            'status',
            'paid_at',
            'updated_at',
        ]
    )
    return Response(
        {
            'success': True,
            'purchase_id': purchase.id,
            'score_id': purchase.score_id,
            'email': purchase.score.user.email,
            'module_id': purchase.score.module_id,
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

    try:
        score = UserScores.objects.select_related('user').get(id=score_id, user__email__iexact=email)
    except UserScores.DoesNotExist:
        return _error('Assessment score not found for this email.', status.HTTP_404_NOT_FOUND)
    if score.module_id.upper() != module_id:
        return _error('Assessment score not found for this module.', status.HTTP_404_NOT_FOUND)

    purchase = Purchase.objects.filter(score=score, status=Purchase.Status.PAID).first()
    return Response(
        {
            'score_id': score.id,
            'purchased': purchase is not None,
            'purchase_id': purchase.id if purchase else None,
            'email': score.user.email,
            'module_id': score.module_id,
            'paid_at': purchase.paid_at if purchase else None,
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

    event_name = event.get('event')
    payment = ((event.get('payload') or {}).get('payment') or {}).get('entity') or {}
    order_id = payment.get('order_id')
    if order_id and event_name in ('payment.captured', 'payment.failed'):
        purchase = Purchase.objects.filter(razorpay_order_id=order_id).first()
        if purchase:
            if event_name == 'payment.captured':
                if (
                    payment.get('status') != 'captured'
                    or payment.get('amount') != purchase.amount_paise
                    or payment.get('currency') != purchase.currency
                ):
                    return _error('Captured payment does not match the purchase order.')
                purchase.razorpay_payment_id = payment.get('id')
                purchase.payment_method = payment.get('method') or ''
                purchase.status = Purchase.Status.PAID
                purchase.paid_at = timezone.now()
                purchase.save(
                    update_fields=[
                        'razorpay_payment_id',
                        'payment_method',
                        'status',
                        'paid_at',
                        'updated_at',
                    ]
                )
            elif purchase.status != Purchase.Status.PAID:
                purchase.status = Purchase.Status.FAILED
                purchase.save(update_fields=['status', 'updated_at'])

    return Response({'received': True, 'event': event_name})
