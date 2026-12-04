"""Razorpay client wrapper.

Only the key id is ever exposed to the browser. Order creation and signature
verification happen server-side with the key secret read from the environment.
"""

import hashlib
import hmac

import razorpay
from django.conf import settings
from razorpay.errors import BadRequestError, GatewayError, ServerError


class RazorpayError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        self.status_code = status_code
        super().__init__(message)


def _credentials() -> tuple[str, str]:
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '') or ''
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '') or ''
    if not key_id or not key_secret:
        raise RazorpayError(
            'Razorpay is not configured on the server.',
            status_code=503,
        )
    return key_id, key_secret


def key_id() -> str:
    return getattr(settings, 'RAZORPAY_KEY_ID', '') or ''


def _raise_api_error(exc: Exception, default_code: int):
    message = str(exc) or 'Razorpay request failed.'
    status_code = 401 if 'auth' in message.lower() else default_code
    raise RazorpayError(message, status_code=status_code) from exc


def create_order(*, amount_paise: int, receipt: str, notes: dict | None = None) -> dict:
    if amount_paise < 100:
        raise RazorpayError(
            'Amount must be at least 100 paise.',
            status_code=400,
        )

    key_id_value, key_secret = _credentials()
    client = razorpay.Client(auth=(key_id_value, key_secret))
    try:
        return client.order.create(
            {
                'amount': amount_paise,
                'currency': 'INR',
                'receipt': receipt,
                'payment_capture': 1,
                'notes': notes or {},
            },
        )
    except BadRequestError as exc:
        _raise_api_error(exc, 400)
    except (ServerError, GatewayError) as exc:
        _raise_api_error(exc, 500)
    except Exception as exc:
        raise RazorpayError(
            'Could not reach Razorpay. Please try again.',
            status_code=502,
        ) from exc


def verify_signature(*, order_id: str, payment_id: str, signature: str) -> bool:
    _, key_secret = _credentials()
    expected = hmac.new(
        key_secret.encode(),
        f'{order_id}|{payment_id}'.encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or '')
