"""Django 6.1+ mailer configuration for the project's SMTP settings."""

from django.conf import settings


def get_mailer_config() -> dict:
    return {
        "backend": "django.core.mail.backends.smtp.EmailBackend",
        "options": {
            "host": getattr(settings, "EMAIL_HOST", "smtp.gmail.com"),
            "port": getattr(settings, "EMAIL_PORT", 587),
            "username": getattr(settings, "EMAIL_HOST_USER", ""),
            "password": getattr(settings, "EMAIL_HOST_PASSWORD", ""),
            "use_tls": getattr(settings, "EMAIL_USE_TLS", True),
            "timeout": getattr(settings, "EMAIL_TIMEOUT", 10),
        },
    }
