from django.contrib import admin

from .models import (
    AMReport,
    BAReport,
    CAReport,
    CLOReport,
    CQReport,
    CSEReport,
    ChatMessage,
    ChatSession,
    DMAReport,
    DPTReport,
    DSCReport,
    EMReport,
    EQReport,
    FAReport,
    IQReport,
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


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    extra = 0
    fields = ("role", "content", "created_at")
    readonly_fields = ("created_at",)
    ordering = ("created_at",)


@admin.register(ChatSession)
class ChatSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "title", "message_count", "created_at", "updated_at")
    list_filter = ("created_at", "updated_at")
    search_fields = ("title", "user__username", "user__email")
    readonly_fields = ("created_at", "updated_at")
    inlines = (ChatMessageInline,)

    @admin.display(description="Messages")
    def message_count(self, obj):
        return obj.messages.count()


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("id", "session", "role", "short_content", "created_at")
    list_filter = ("role", "created_at")
    search_fields = ("content", "session__title", "session__user__username", "session__user__email")
    readonly_fields = ("created_at",)

    @admin.display(description="Content")
    def short_content(self, obj):
        return obj.content[:60]


class ModuleReportAdmin(admin.ModelAdmin):
    list_display = ("report_uid", "id", "user_profile", "overall_score", "upvotes", "completed_at", "created_at")
    list_filter = ("completed_at",)
    search_fields = ("report_uid", "user_profile__email", "user_profile__name", "user_profile__user__username")
    readonly_fields = ("report_uid", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("report_uid", "user_profile", "overall_score", "upvotes", "completed_at")}),
        ("Questions & Answers", {"fields": ("questions", "answers", "question_insights")}),
        ("Report", {"fields": ("summary", "report", "parameters", "insights", "timing")}),
        ("Profile Extras", {"fields": ("archetype", "historical_figure", "media_urls")}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )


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
    IQReport,
    LPReport,
    MRReport,
    PAReport,
    PSYReport,
    RIReport,
    SMReport,
    SQReport,
):
    admin.site.register(_report_model, ModuleReportAdmin)
