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
EMAIL_CHANGE_SALT = "traitence.email-change"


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
    profile = UserProfile.objects.filter(user=user).first()
    if profile is None:
        profile = UserProfile.objects.filter(email__iexact=email).first()
        if profile and profile.user_id != user.id:
            profile = None
    if profile is None:
        profile = UserProfile(user=user, email=email, name="")
        profile.save()
    elif (profile.email or "").lower() != email:
        profile.email = email
        profile.save(update_fields=["email"])
    return user, profile


def _registered(email: str) -> bool:
    if not email:
        return False
    return UserProfile.objects.filter(email__iexact=email).exclude(name="").exists()


def _email_in_use(email: str, exclude_user_id: int | None = None) -> bool:
    User = get_user_model()
    users = User.objects.filter(email__iexact=email)
    usernames = User.objects.filter(username__iexact=email)
    profiles = UserProfile.objects.filter(email__iexact=email)
    if exclude_user_id is not None:
        users = users.exclude(pk=exclude_user_id)
        usernames = usernames.exclude(pk=exclude_user_id)
        profiles = profiles.exclude(user_id=exclude_user_id)
    return users.exists() or usernames.exists() or profiles.exists()


def _code_hash(code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).hexdigest()


def get_authenticated_user(request):
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user
    return None


def _send_otp_email(email: str, code: str) -> None:
    subject = "Your Traitence verification code"
    text = (
        "Hello,\n\n"
        "We received a request to verify your email address for your Traitence account. "
        "Use the one-time password (OTP) below to continue.\n\n"
        "Your verification code is:\n\n"
        f"{code}\n\n"
        "This code is valid for 5 minutes.\n\n"
        "For your security, do not share this code with anyone. Traitence will never ask you for your OTP.\n\n"
        "Regards,\n"
        "Team Traitence\n\n"
        "--\n"
        "© 2026 Traitence\n"
        "Bengaluru, Karnataka, India\n"
        "Visit website: https://traitence.me\n"
        "Terms and Conditions: https://traitence.me/tac\n"
        "Contact Support: hey@traitence.me\n\n"
        "This is an automated email. Please do not reply to this message.\n"
    )
    html = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:0;background:#f4f6f3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f6f3;padding:40px 16px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid #e6ece8;border-radius:20px;overflow:hidden;box-shadow:0 16px 40px -24px rgba(22,36,28,0.18);">
            <tr>
              <td style="height:6px;background:#244b37;font-size:0;line-height:0;">&nbsp;</td>
            </tr>
            <tr>
              <td style="padding:36px 40px 8px;">
                <h1 style="margin:0;font-size:24px;font-weight:600;letter-spacing:-0.02em;color:#16241c;">Your verification code</h1>
              </td>
            </tr>
            <tr>
              <td style="padding:16px 40px 0;font-size:15px;line-height:1.7;color:#33423a;">Hello,</td>
            </tr>
            <tr>
              <td style="padding:12px 40px 0;font-size:15px;line-height:1.7;color:#5c6b61;">
                We received a request to verify your email address for your Traitence account. Use the one-time password (OTP) below to continue.
              </td>
            </tr>
            <tr>
              <td style="padding:28px 40px 0;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f8f5;border:1px dashed #b9cbc0;border-radius:16px;">
                  <tr>
                    <td align="center" style="padding:24px 16px;">
                      <div style="font-size:11px;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#6b7a70;">One-time password</div>
                      <div style="padding-top:10px;font-size:36px;line-height:1.2;font-weight:700;color:#244b37;">{code}</div>
                      <div style="padding-top:12px;font-size:13px;color:#5c6b61;">Valid for 5 minutes</div>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            <tr>
              <td style="padding:24px 40px 0;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fbf6ec;border-left:3px solid #d6a752;border-radius:8px;">
                  <tr>
                    <td style="padding:12px 16px;font-size:13px;line-height:1.7;color:#6b5a35;">
                      For your security, do not share this code with anyone. Traitence will never ask you for your OTP.
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            <tr>
              <td style="padding:28px 40px 32px;font-size:15px;line-height:1.7;color:#33423a;">
                Regards,<br /><span style="font-weight:600;color:#16241c;">Team Traitence</span>
              </td>
            </tr>
            <tr>
              <td style="padding:24px 40px 32px;border-top:1px solid #e6ece8;background:#fafbf9;font-size:12px;line-height:1.9;color:#7a8780;">
                <div>&copy; 2026 Traitence &middot; Bengaluru, Karnataka, India</div>
                <div style="padding-top:6px;">
                  <a href="https://traitence.me" style="color:#244b37;text-decoration:underline;">Visit website</a>
                  <span style="padding:0 8px;color:#c4cfc8;">|</span>
                  <a href="https://traitence.me/tac" style="color:#244b37;text-decoration:underline;">Terms and Conditions</a>
                  <span style="padding:0 8px;color:#c4cfc8;">|</span>
                  <a href="mailto:hey@traitence.me" style="color:#244b37;text-decoration:underline;">Contact Support</a>
                </div>
                <div style="padding-top:10px;color:#98a39c;">This is an automated email. Please do not reply to this message.</div>
              </td>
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


@api_view(["POST", "DELETE"])
@permission_classes([AllowAny])
def delete_account(request):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    email = user.email
    auth_logout(request._request)
    user.delete()
    logger.info("Account deleted for %s", email)
    return Response({"success": True})


@api_view(["POST"])
@permission_classes([AllowAny])
def request_email_change(request):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    email = _email(request.data.get("email"))
    if not email or "@" not in email:
        return Response({"detail": "Enter a valid email address."}, status=status.HTTP_400_BAD_REQUEST)
    if (user.email or "").lower() == email:
        return Response({"detail": "That is already your email address."}, status=status.HTTP_400_BAD_REQUEST)
    if _email_in_use(email, exclude_user_id=user.pk):
        return Response(
            {"detail": "That email is already linked to another account."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = signing.dumps(
        {"email": email, "code_hash": _code_hash(code), "purpose": "change-email", "user_id": user.pk},
        salt=EMAIL_CHANGE_SALT,
    )
    try:
        _send_otp_email(email, code)
    except Exception:
        logger.exception("Could not send the email-change OTP to %s", email)
        return Response(
            {"detail": "We couldn't send the code right now. Please try again."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    logger.info("Email-change OTP sent to %s", email)
    return Response(
        {
            "success": True,
            "email": email,
            "challenge": challenge,
            "expires_in": OTP_TTL_SECONDS,
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def verify_email_change(request):
    user = get_authenticated_user(request)
    if user is None:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    email = _email(request.data.get("email"))
    code = str(request.data.get("otp") or "").strip()
    challenge = request.data.get("challenge")
    if not email or not code or not isinstance(challenge, str):
        return Response({"detail": "Enter the code sent to your new email."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        payload = signing.loads(challenge, salt=EMAIL_CHANGE_SALT, max_age=OTP_TTL_SECONDS)
    except signing.SignatureExpired:
        return Response({"detail": "That code expired. Request a new one."}, status=status.HTTP_400_BAD_REQUEST)
    except signing.BadSignature:
        return Response({"detail": "That code is not valid. Request a new one."}, status=status.HTTP_400_BAD_REQUEST)

    if payload.get("purpose") != "change-email" or payload.get("user_id") != user.pk:
        return Response(
            {"detail": "This code was generated for a different request."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if payload.get("email") != email:
        return Response(
            {"detail": "This code was generated for a different email."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not hmac.compare_digest(str(payload.get("code_hash", "")), _code_hash(code)):
        return Response({"detail": "That code is incorrect. Try again."}, status=status.HTTP_400_BAD_REQUEST)
    if _email_in_use(email, exclude_user_id=user.pk):
        return Response(
            {"detail": "That email is already linked to another account."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    old_email = (user.email or "").lower()
    updates = ["email"]
    user.email = email
    if (user.username or "").lower() == old_email:
        user.username = email
        updates.append("username")
    user.save(update_fields=updates)

    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={"email": email, "name": email.split("@")[0]},
    )
    profile.email = email
    profile.save(update_fields=["email"])

    logger.info("Email changed from %s to %s", old_email, email)
    return Response({"success": True, "email": email})
