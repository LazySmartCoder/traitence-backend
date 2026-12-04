from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from TraitenceApp.views import PaymentOrderCreateView, PaymentVerifyView

admin.site.site_header = "Traitence"
admin.site.site_title = "Traitence"
admin.site.index_title = "Traitence Administration Panel"

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/v1/', include('TraitenceApp.api_urls')),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path(
        'api/docs/',
        SpectacularSwaggerView.as_view(url_name='schema'),
        name='swagger-ui',
    ),
    path(
        'api/redoc/',
        SpectacularRedocView.as_view(url_name='schema'),
        name='redoc',
    ),
    path('api/create-order', PaymentOrderCreateView.as_view()),
    path(
        'api/create-order/',
        PaymentOrderCreateView.as_view(),
        name='create-order',
    ),
    path('api/verify-payment', PaymentVerifyView.as_view()),
    path(
        'api/verify-payment/',
        PaymentVerifyView.as_view(),
        name='verify-payment',
    ),
    path('api/', include('TraitenceApp.urls')),
]
