from django.contrib import admin

from .models import (
    AMReport,
    BAReport,
    CAReport,
    CLOReport,
    CQReport,
    CSEReport,
    DMAReport,
    DPTReport,
    DSCReport,
    EMReport,
    EQReport,
    FAReport,
    LPReport,
    MRReport,
    PAReport,
    PSYReport,
    RIReport,
    SMReport,
    SQReport,
    UserProfile,
)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "username", "name", "email", "mobile", "subscribed", "updated_at")
    list_filter = ("subscribed",)
    search_fields = ("username", "user__username", "name", "email", "mobile")


class ModuleReportAdmin(admin.ModelAdmin):
    list_display = ("id", "user_profile", "overall_score", "model_used", "completed_at", "created_at")
    list_filter = ("completed_at",)
    search_fields = ("user_profile__email", "user_profile__name", "user_profile__user__username")


for _report_model in (
    AMReport,
    BAReport,
    CAReport,
    CLOReport,
    CQReport,
    CSEReport,
    DMAReport,
    DPTReport,
    DSCReport,
    EMReport,
    EQReport,
    FAReport,
    LPReport,
    MRReport,
    PAReport,
    PSYReport,
    RIReport,
    SMReport,
    SQReport,
):
    admin.site.register(_report_model, ModuleReportAdmin)
