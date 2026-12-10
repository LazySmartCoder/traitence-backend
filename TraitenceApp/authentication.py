from __future__ import annotations

from rest_framework.authentication import SessionAuthentication


class SessionAuthenticationNoCSRF(SessionAuthentication):
    def enforce_csrf(self, request):
        return
