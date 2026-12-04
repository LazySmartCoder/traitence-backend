from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import TraitViewSet, api_root

router = DefaultRouter()
router.register(r'traits', TraitViewSet)

urlpatterns = [
    path('', api_root, name='api-root'),
    path('', include(router.urls)),
]
