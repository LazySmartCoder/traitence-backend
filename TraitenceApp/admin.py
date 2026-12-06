from django.contrib import admin

from .models import Purchase, UserProfile, UserScores


@admin.register(UserScores)
class UserScoresAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "module_id", "overall_score", "completed_at", "created_at")
    list_filter = ("module_id",)
    search_fields = ("user__email", "user__username", "module_id", "module_name")


@admin.register(Purchase)
class PurchaseAdmin(admin.ModelAdmin):
    list_display = ("id", "score", "razorpay_order_id", "amount_paise", "currency", "status", "paid_at")
    list_filter = ("status", "currency")
    search_fields = ("score__user__email", "score__module_id", "razorpay_order_id", "razorpay_payment_id")


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "name", "email", "mobile", "subscribed", "updated_at")
    list_filter = ("subscribed",)
    search_fields = ("user__username", "name", "email", "mobile")
