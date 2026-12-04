from django.urls import path
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.routers import DefaultRouter

from .views import (
    AssessmentAttemptViewSet,
    AssessmentModuleViewSet,
)

router = DefaultRouter()
router.register(r'modules', AssessmentModuleViewSet, basename='module')
router.register(r'attempts', AssessmentAttemptViewSet, basename='attempt')

urlpatterns = [
    path('auth/token/', ObtainAuthToken.as_view(), name='auth-token'),
] + router.urls
