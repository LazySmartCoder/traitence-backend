from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import UserProfile

logger = logging.getLogger(__name__)

OTP_TTL_SECONDS = 5 * 60
OTP_SALT = "traitence.otp"


def _email(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _get_or_create_user(email: str):
    User = get_user_model()
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        user = User.objects.filter(username__iexact=email).first()
    if user is None:
        user = User(username=email, email=email)
        user.set_unusable_password()
        user.save()
    else:
        updates = []
        if (user.email or "").lower() != email:
            user.email = email
            updates.append("email")
        if updates:
            user.save(update_fields=updates)
    profile, _ = UserProfile.objects.get_or_create(user=user, defaults={"email": email, "name": email.split("@")[0]})
    if (profile.email or "").lower() != email:
        profile.email = email
        profile.save(update_fields=["email"])
    return user, profile


def _registered(email: str) -> bool:
    if not email:
        return False
    return UserProfile.objects.filter(email__iexact=email).exists() or get_user_model().objects.filter(email__iexact=email).exists()


def _code_hash(code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).hexdigest()


def get_authenticated_user(request):
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user
    return None


def _send_otp_email(email: str, code: str) -> None:
    subject = f"Your Traitence code: {code}"
    text = (
        f"Your Traitence verification code is {code}.\n\n"
        "Enter it to continue. It expires in 5 minutes.\n\n"
        "If you didn't request this, you can safely ignore this email.\n"
    )
    html = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:0;background:#f7f8f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f7f8f5;padding:32px 16px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:440px;background:#ffffff;border-radius:24px;padding:32px;">
            <tr>
              <td style="font-size:12px;letter-spacing:.16em;text-transform:uppercase;color:#6b7a70;">Traitence</td>
            </tr>
            <tr>
              <td style="padding-top:12px;font-size:24px;font-weight:600;color:#16241c;">Your verification code</td>
            </tr>
            <tr>
              <td style="padding-top:8px;font-size:15px;line-height:1.6;color:#5c6b61;">Enter this code to continue. It expires in 5 minutes.</td>
            </tr>
            <tr>
              <td style="padding-top:24px;">
                <span style="display:inline-block;background:#244b37;color:#ffffff;border-radius:16px;padding:16px 24px;font-size:30px;letter-spacing:.35em;font-weight:600;">{code}</span>
              </td>
            </tr>
            <tr>
              <td style="padding-top:24px;font-size:13px;line-height:1.6;color:#8a978f;">If you didn't request this code, you can safely ignore this email.</td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""
    message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [email])
    message.attach_alternative(html, "text/html")
    if message.send() != 1:
        raise RuntimeError("The email backend did not accept the message.")


@api_view(["POST"])
@permission_classes([AllowAny])
def request_otp(request):
    email = _email(request.data.get("email"))
    if not email or "@" not in email:
        return Response({"detail": "Enter a valid email address."}, status=status.HTTP_400_BAD_REQUEST)

    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = signing.dumps({"email": email, "code_hash": _code_hash(code)}, salt=OTP_SALT)

    try:
        _send_otp_email(email, code)
    except Exception:
        logger.exception("Could not send the OTP email to %s", email)
        return Response(
            {"detail": "We couldn't send the code right now. Please try again."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    logger.info("OTP email sent to %s", email)

    return Response(
        {
            "success": True,
            "email": email,
            "challenge": challenge,
            "expires_in": OTP_TTL_SECONDS,
            "registered": _registered(email),
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def verify_otp(request):
    email = _email(request.data.get("email"))
    code = str(request.data.get("otp") or "").strip()
    challenge = request.data.get("challenge")

    if not email or not code or not challenge or not isinstance(challenge, str):
        return Response(
            {"detail": "Enter the code generated for your email."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        payload = signing.loads(challenge, salt=OTP_SALT, max_age=OTP_TTL_SECONDS)
    except signing.SignatureExpired:
        return Response({"detail": "That code expired. Request a new one."}, status=status.HTTP_400_BAD_REQUEST)
    except signing.BadSignature:
        return Response({"detail": "That code is not valid. Request a new one."}, status=status.HTTP_400_BAD_REQUEST)

    if payload.get("email") != email:
        return Response(
            {"detail": "This code was generated for a different email."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not hmac.compare_digest(str(payload.get("code_hash", "")), _code_hash(code)):
        return Response({"detail": "That code is incorrect. Try again."}, status=status.HTTP_400_BAD_REQUEST)

    user, profile = _get_or_create_user(email)
    auth_login(request._request, user, backend="django.contrib.auth.backends.ModelBackend")
    logger.info("Login session created for %s", email)

    return Response(
        {
            "success": True,
            "authenticated": True,
            "email": user.email or email,
            "expires_in": int(getattr(settings, "SESSION_COOKIE_AGE", 60 * 60 * 24 * 30)),
            "registered": _registered(email),
            "name": profile.name,
            "username": profile.username,
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def logout(request):
    user = get_authenticated_user(request)
    if user and user.email:
        logger.info("Logout requested for %s", user.email)
    auth_logout(request._request)
    return Response({"success": True})
