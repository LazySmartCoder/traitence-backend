from django.contrib import admin
from django.urls import include, path

from TraitenceApp.views import api_root

admin.site.site_header = "Traitence"
admin.site.site_title = "Traitence"
admin.site.index_title = "Traitence Administration Panel"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("TraitenceApp.api_urls")),
    path("", api_root, name="api-root"),
]
