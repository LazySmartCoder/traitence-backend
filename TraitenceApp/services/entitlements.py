"""Server-side entitlement verification for detailed (paid) results."""

from __future__ import annotations

from typing import Optional

from django.core.exceptions import ObjectDoesNotExist

from ..models import AssessmentAttempt


def user_can_view_detailed(attempt: AssessmentAttempt, user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_staff', False):
        return True
    if attempt.user_id != user.id:
        return False
    try:
        entitlement = attempt.entitlement
    except ObjectDoesNotExist:
        return False
    return bool(
        entitlement
        and entitlement.user_id == user.id
        and entitlement.is_valid
    )


def get_active_entitlement(attempt: AssessmentAttempt) -> Optional[object]:
    try:
        entitlement = attempt.entitlement
    except ObjectDoesNotExist:
        return None
    return entitlement if entitlement.is_valid else None
