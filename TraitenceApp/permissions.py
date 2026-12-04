from rest_framework.permissions import BasePermission


class IsAttemptOwner(BasePermission):
    """Allow access only to the owner of an attempt (or staff)."""

    message = 'You do not have access to this assessment attempt.'

    def has_object_permission(self, request, view, obj):
        if request.user and request.user.is_staff:
            return True
        return bool(request.user and obj.user_id == request.user.id)
