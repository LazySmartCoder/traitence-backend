from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import razorpay
from django.conf import settings


def get_client() -> razorpay.Client:
    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        raise RuntimeError('Razorpay keys are not configured.')
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def _is_plus_plan(plan: dict[str, Any]) -> bool:
    item = plan.get('item') or {}
    return (
        item.get('amount') == settings.PLUS_PRICE_PAISE
        and item.get('currency') == 'INR'
        and plan.get('period') == 'monthly'
        and plan.get('interval') == 1
    )


def ensure_plus_plan() -> str:
    configured = getattr(settings, 'RAZORPAY_PLUS_PLAN_ID', '')
    if configured:
        return configured

    client = get_client()
    existing = client.plan.all({'count': 100}).get('items', [])
    for plan in existing:
        if _is_plus_plan(plan):
            return plan['id']

    plan = client.plan.create(
        {
            'period': 'monthly',
            'interval': 1,
            'item': {
                'name': 'Traitence Plus',
                'amount': settings.PLUS_PRICE_PAISE,
                'currency': 'INR',
                'description': 'All assessments, full reports and TraitenceAI.',
            },
            'notes': {'product': 'traitence-plus'},
        }
    )
    return plan['id']


def _notes(email: str, extra: dict[str, Any] | None = None) -> dict[str, str]:
    notes = {'email': email}
    if extra:
        notes.update({key: str(value) for key, value in extra.items() if value})
    return notes


def create_plus_subscription(email: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    client = get_client()
    plan_id = ensure_plus_plan()
    return client.subscription.create(
        {
            'plan_id': plan_id,
            'total_count': settings.PLUS_PLAN_TOTAL_COUNT,
            'quantity': 1,
            'customer_notify': 1,
            'notes': _notes(email, extra),
        }
    )


def fetch_subscription(subscription_id: str) -> dict[str, Any]:
    return get_client().subscription.fetch(subscription_id)


def create_report_order(email: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    client = get_client()
    return client.order.create(
        {
            'amount': settings.REPORT_PRICE_PAISE,
            'currency': 'INR',
            'receipt': f'traitence-{int(time.time() * 1000)}',
            'notes': _notes(email, extra),
        }
    )


def fetch_payment(payment_id: str) -> dict[str, Any]:
    return get_client().payment.fetch(payment_id)


def verify_payment_signature(payment_id: str, order_id: str, signature: str) -> bool:
    try:
        get_client().utility.verify_payment_signature(
            {
                'razorpay_payment_id': payment_id,
                'razorpay_order_id': order_id,
                'razorpay_signature': signature,
            }
        )
        return True
    except Exception:
        return False


def verify_subscription_signature(payment_id: str, subscription_id: str, signature: str) -> bool:
    try:
        get_client().utility.verify_subscription_payment_signature(
            {
                'razorpay_payment_id': payment_id,
                'razorpay_subscription_id': subscription_id,
                'razorpay_signature': signature,
            }
        )
        return True
    except Exception:
        return False


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
