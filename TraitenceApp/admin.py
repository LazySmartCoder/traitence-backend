from django.contrib import admin

from .models import (
    AnswerOption,
    AssessmentAttempt,
    AssessmentDimension,
    AssessmentEntitlement,
    AssessmentModule,
    AssessmentResult,
    AssessmentSubmission,
    DimensionScore,
    PaymentOrder,
    PublicUser,
    Question,
    QuestionBankIssue,
    QuestionnaireVersion,
    QuestionResponse,
    Trait,
)


@admin.register(Trait)
class TraitAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'created_at']


@admin.register(QuestionnaireVersion)
class QuestionnaireVersionAdmin(admin.ModelAdmin):
    list_display = [
        'code',
        'total_modules',
        'total_questions',
        'is_active',
        'imported_at',
    ]
    list_filter = ['is_active']


@admin.register(AssessmentModule)
class AssessmentModuleAdmin(admin.ModelAdmin):
    list_display = ['display_code', 'title', 'slug', 'order', 'is_active']
    list_filter = ['is_active']
    search_fields = ['title', 'slug']
    prepopulated_fields = {'slug': ('title',)}


class AssessmentDimensionInline(admin.TabularInline):
    model = AssessmentDimension
    extra = 0


@admin.register(AssessmentDimension)
class AssessmentDimensionAdmin(admin.ModelAdmin):
    list_display = ['name', 'module', 'order', 'scoring_kind']
    list_filter = ['scoring_kind', 'module']
    search_fields = ['name', 'module__title']


class AnswerOptionInline(admin.TabularInline):
    model = AnswerOption
    extra = 0


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = [
        'code',
        'module',
        'order',
        'question_type',
        'is_reverse_scored',
        'is_active',
    ]
    list_filter = ['question_type', 'is_active', 'is_reverse_scored', 'module']
    search_fields = ['code', 'text']
    inlines = [AnswerOptionInline]


@admin.register(AnswerOption)
class AnswerOptionAdmin(admin.ModelAdmin):
    list_display = ['question', 'order', 'text', 'value', 'is_correct']
    list_filter = ['is_correct']
    search_fields = ['question__code', 'text']


class QuestionResponseInline(admin.TabularInline):
    model = QuestionResponse
    extra = 0
    readonly_fields = ['question', 'selected_option', 'numeric_value', 'text_value']


@admin.register(AssessmentAttempt)
class AssessmentAttemptAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'user',
        'module',
        'status',
        'answered_count',
        'total_question_count',
        'completion_ratio',
        'started_at',
    ]
    list_filter = ['status', 'module']
    search_fields = ['user__username', 'id']
    readonly_fields = ['id', 'started_at', 'updated_at']
    inlines = [QuestionResponseInline]


@admin.register(AssessmentResult)
class AssessmentResultAdmin(admin.ModelAdmin):
    list_display = [
        'attempt',
        'status',
        'objective_percentage',
        'overall_completion_ratio',
        'computed_at',
    ]
    list_filter = ['status']


@admin.register(DimensionScore)
class DimensionScoreAdmin(admin.ModelAdmin):
    list_display = [
        'name',
        'result',
        'answered',
        'total',
        'normalized_score',
        'status',
    ]
    list_filter = ['status', 'scoring_kind']


@admin.register(AssessmentEntitlement)
class AssessmentEntitlementAdmin(admin.ModelAdmin):
    list_display = [
        'attempt',
        'user',
        'product_code',
        'is_active',
        'granted_at',
        'expires_at',
    ]
    list_filter = ['is_active', 'product_code']


@admin.register(QuestionBankIssue)
class QuestionBankIssueAdmin(admin.ModelAdmin):
    list_display = [
        'severity',
        'code',
        'module',
        'question',
        'is_resolved',
        'created_at',
    ]
    list_filter = ['severity', 'is_resolved']
    search_fields = ['message', 'code']


@admin.register(PublicUser)
class PublicUserAdmin(admin.ModelAdmin):
    list_display = ['email', 'name', 'created_at', 'submission_count']
    search_fields = ['email', 'name']
    readonly_fields = ['created_at', 'updated_at']

    @admin.display(description='Submissions')
    def submission_count(self, obj):
        return obj.submissions.count()


@admin.register(AssessmentSubmission)
class AssessmentSubmissionAdmin(admin.ModelAdmin):
    list_display = [
        'email',
        'module_title',
        'overall_score',
        'correct_count',
        'total_questions',
        'created_at',
    ]
    list_filter = ['module_slug', 'created_at']
    search_fields = ['user__email', 'module_title', 'module_slug']
    readonly_fields = ['created_at', 'client_completed_at']

    @admin.display(description='Email')
    def email(self, obj):
        return obj.user.email


@admin.register(PaymentOrder)
class PaymentOrderAdmin(admin.ModelAdmin):
    list_display = [
        'razorpay_order_id',
        'email',
        'module_title',
        'amount_paise',
        'status',
        'created_at',
        'paid_at',
    ]
    list_filter = ['status', 'currency', 'created_at']
    search_fields = [
        'razorpay_order_id',
        'razorpay_payment_id',
        'user__email',
        'module_title',
    ]
    readonly_fields = [
        'razorpay_order_id',
        'razorpay_payment_id',
        'razorpay_signature',
        'created_at',
        'paid_at',
    ]

    @admin.display(description='Email')
    def email(self, obj):
        return obj.user.email
