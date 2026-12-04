import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models


class Trait(models.Model):
    """Legacy demo model retained to preserve existing functionality."""

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class QuestionnaireVersion(models.Model):
    code = models.CharField(max_length=50, unique=True)
    source_file = models.CharField(max_length=255, blank=True)
    source_checksum = models.CharField(max_length=64, blank=True)
    total_modules = models.PositiveIntegerField(default=0)
    total_questions = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    imported_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Questionnaire v{self.code}'


class AssessmentModule(models.Model):
    slug = models.SlugField(max_length=100, unique=True)
    display_code = models.CharField(max_length=10, blank=True)
    order = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    estimated_duration_minutes = models.PositiveIntegerField(default=10)
    version = models.ForeignKey(
        QuestionnaireVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='modules',
    )
    is_active = models.BooleanField(default=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['order'], name='unique_module_order'),
        ]

    def __str__(self):
        return f'{self.display_code} {self.title}'.strip()

    @property
    def question_count(self):
        return self.questions.filter(is_active=True).count()

    @property
    def total_question_count(self):
        return self.questions.count()


class ScoringKind(models.TextChoices):
    OBJECTIVE = 'objective', 'Objective'
    LIKERT = 'likert', 'Likert self-report'
    OPEN_ENDED = 'open_ended', 'Open-ended / rubric'
    PREFERENCE = 'preference', 'Preference (independent profile)'
    INTEREST = 'interest', 'Interest (independent profile)'


class AssessmentDimension(models.Model):
    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.CASCADE,
        related_name='dimensions',
    )
    name = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    scoring_kind = models.CharField(
        max_length=20,
        choices=ScoringKind.choices,
        default=ScoringKind.LIKERT,
    )
    scale_label = models.CharField(max_length=50, blank=True)
    description = models.TextField(blank=True)
    min_completion_ratio = models.FloatField(default=0.80)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['module', 'order'],
                name='unique_dimension_order_per_module',
            ),
        ]

    def __str__(self):
        return f'{self.module.slug} / {self.name}'


class Question(models.Model):
    class QuestionType(models.TextChoices):
        MCQ = 'mcq', 'Single-choice MCQ'
        LIKERT = 'likert', 'Likert scale'
        OPEN_ENDED = 'open_ended', 'Open-ended'
        PREFERENCE = 'preference', 'Preference'

    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.CASCADE,
        related_name='questions',
    )
    dimension = models.ForeignKey(
        AssessmentDimension,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='questions',
    )
    version = models.ForeignKey(
        QuestionnaireVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='questions',
    )
    code = models.CharField(max_length=64, unique=True)
    order = models.PositiveIntegerField(default=0)
    text = models.TextField()
    question_type = models.CharField(
        max_length=20,
        choices=QuestionType.choices,
        default=QuestionType.LIKERT,
    )
    is_reverse_scored = models.BooleanField(default=False)
    is_objective = models.BooleanField(default=False)
    is_preference = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_excluded = models.BooleanField(default=False)
    exclusion_reason = models.TextField(blank=True)
    scoring_weight = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        default=Decimal('1.000'),
    )
    max_score = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        default=Decimal('1.000'),
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['module__order', 'order', 'id']
        indexes = [
            models.Index(fields=['module', 'order']),
            models.Index(fields=['module', 'dimension']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['module', 'order'],
                name='unique_question_order_per_module',
            ),
        ]

    def __str__(self):
        return f'{self.code}: {self.text[:60]}'

    @property
    def correct_option(self):
        return self.options.filter(is_correct=True).first()


class AnswerOption(models.Model):
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name='options',
    )
    order = models.PositiveIntegerField(default=0)
    text = models.CharField(max_length=500)
    value = models.IntegerField(null=True, blank=True)
    is_correct = models.BooleanField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['question', 'order'],
                name='unique_option_order_per_question',
            ),
        ]

    def __str__(self):
        return f'{self.question.code} option {self.order}'


class AssessmentAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'In progress'
        SUBMITTED = 'submitted', 'Submitted'
        SCORED = 'scored', 'Scored'
        PENDING_EVALUATION = 'pending_evaluation', 'Pending evaluation'
        INSUFFICIENT_DATA = 'insufficient_data', 'Insufficient data'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='assessment_attempts',
    )
    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.CASCADE,
        related_name='attempts',
    )
    version = models.ForeignKey(
        QuestionnaireVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='attempts',
    )
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
    )
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    scored_at = models.DateTimeField(null=True, blank=True)
    answered_count = models.PositiveIntegerField(default=0)
    total_question_count = models.PositiveIntegerField(default=0)
    completion_ratio = models.FloatField(default=0.0)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['user', 'module']),
            models.Index(fields=['user', 'status']),
        ]

    def __str__(self):
        return f'Attempt {self.id} ({self.module.slug})'

    @property
    def is_submitted(self):
        return self.status in {
            self.Status.SUBMITTED,
            self.Status.SCORED,
            self.Status.PENDING_EVALUATION,
            self.Status.INSUFFICIENT_DATA,
        }

    @property
    def has_active_entitlement(self):
        entitlement = getattr(self, 'entitlement', None)
        return bool(entitlement and entitlement.is_valid)


class QuestionResponse(models.Model):
    attempt = models.ForeignKey(
        AssessmentAttempt,
        on_delete=models.CASCADE,
        related_name='responses',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name='responses',
    )
    selected_option = models.ForeignKey(
        AnswerOption,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='responses',
    )
    numeric_value = models.IntegerField(null=True, blank=True)
    text_value = models.TextField(blank=True)
    is_correct = models.BooleanField(null=True, blank=True)
    raw_score = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )
    corrected_value = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )
    answered_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['question__order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['attempt', 'question'],
                name='unique_response_per_attempt_question',
            ),
        ]
        indexes = [
            models.Index(fields=['attempt', 'question']),
            models.Index(fields=['question']),
        ]

    def __str__(self):
        return f'{self.attempt_id} / {self.question.code}'


class AssessmentResult(models.Model):
    class Status(models.TextChoices):
        COMPLETE = 'complete', 'Complete'
        PENDING_EVALUATION = 'pending_evaluation', 'Pending evaluation'
        INSUFFICIENT_DATA = 'insufficient_data', 'Insufficient data'

    attempt = models.OneToOneField(
        AssessmentAttempt,
        on_delete=models.CASCADE,
        related_name='result',
    )
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.COMPLETE,
    )
    objective_score = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=Decimal('0.000'),
    )
    objective_max = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=Decimal('0.000'),
    )
    objective_percentage = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    self_report = models.JSONField(default=dict, blank=True)
    preference_profile = models.JSONField(default=dict, blank=True)
    creative_evaluation = models.JSONField(default=dict, blank=True)
    overall_completion_ratio = models.FloatField(default=0.0)
    engine_version = models.CharField(max_length=20, blank=True)
    is_final = models.BooleanField(default=True)
    computed_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-computed_at']

    def __str__(self):
        return f'Result for attempt {self.attempt_id}'


class DimensionScore(models.Model):
    class Status(models.TextChoices):
        SCORED = 'scored', 'Scored'
        INSUFFICIENT_DATA = 'insufficient_data', 'Insufficient data'
        PENDING_EVALUATION = 'pending_evaluation', 'Pending evaluation'
        NOT_APPLICABLE = 'not_applicable', 'Not applicable'

    result = models.ForeignKey(
        AssessmentResult,
        on_delete=models.CASCADE,
        related_name='dimension_scores',
    )
    dimension = models.ForeignKey(
        AssessmentDimension,
        on_delete=models.CASCADE,
        related_name='scores',
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=200)
    scoring_kind = models.CharField(
        max_length=20,
        choices=ScoringKind.choices,
        default=ScoringKind.LIKERT,
    )
    answered = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    completion_ratio = models.FloatField(default=0.0)
    raw_mean = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
    )
    normalized_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.SCORED,
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['dimension__order', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['result', 'dimension'],
                name='unique_dimension_score_per_result',
            ),
        ]

    def __str__(self):
        return f'{self.name}: {self.normalized_score}'


class AssessmentEntitlement(models.Model):
    attempt = models.OneToOneField(
        AssessmentAttempt,
        on_delete=models.CASCADE,
        related_name='entitlement',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='assessment_entitlements',
    )
    product_code = models.CharField(max_length=64, default='detailed_report')
    reference = models.CharField(max_length=128, blank=True)
    is_active = models.BooleanField(default=True)
    granted_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-granted_at']

    def __str__(self):
        return f'Entitlement {self.attempt_id} ({self.product_code})'

    @property
    def is_valid(self):
        from django.utils import timezone

        if not self.is_active:
            return False
        if self.expires_at and self.expires_at <= timezone.now():
            return False
        return True


class QuestionBankIssue(models.Model):
    class Severity(models.TextChoices):
        INFO = 'info', 'Info'
        WARNING = 'warning', 'Warning'
        ERROR = 'error', 'Error'

    version = models.ForeignKey(
        QuestionnaireVersion,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='issues',
    )
    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='issues',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='issues',
    )
    severity = models.CharField(
        max_length=20,
        choices=Severity.choices,
        default=Severity.WARNING,
    )
    code = models.CharField(max_length=64, blank=True)
    message = models.TextField()
    details = models.JSONField(default=dict, blank=True)
    is_resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'[{self.severity}] {self.message[:60]}'


class PublicUser(models.Model):
    """Lightweight participant profile captured from the public frontend.

    This is intentionally separate from ``AUTH_USER_MODEL``: public visitors can
    complete an assessment and save a report without creating a login account.
    """

    email = models.EmailField(unique=True)
    name = models.CharField(max_length=150, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email


class AssessmentSubmission(models.Model):
    """A completed public assessment result saved from the frontend."""

    user = models.ForeignKey(
        PublicUser,
        on_delete=models.CASCADE,
        related_name='submissions',
    )
    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='public_submissions',
    )
    module_slug = models.SlugField(max_length=100)
    source_slug = models.SlugField(max_length=100, blank=True)
    module_title = models.CharField(max_length=200)
    answers = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    overall_score = models.FloatField(null=True, blank=True)
    correct_count = models.PositiveIntegerField(null=True, blank=True)
    total_questions = models.PositiveIntegerField(null=True, blank=True)
    client_completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'module_slug']),
            models.Index(fields=['module_slug', 'created_at']),
        ]

    def __str__(self):
        return f'{self.user.email} — {self.module_title} (#{self.pk})'


class PaymentOrder(models.Model):
    """A Razorpay order holding a completed result until payment succeeds."""

    class Status(models.TextChoices):
        CREATED = 'created', 'Created'
        PAID = 'paid', 'Paid'
        FAILED = 'failed', 'Failed'

    user = models.ForeignKey(
        PublicUser,
        on_delete=models.CASCADE,
        related_name='payment_orders',
    )
    module = models.ForeignKey(
        AssessmentModule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payment_orders',
    )
    submission = models.OneToOneField(
        AssessmentSubmission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payment_order',
    )
    razorpay_order_id = models.CharField(max_length=128, unique=True)
    razorpay_payment_id = models.CharField(max_length=128, blank=True)
    razorpay_signature = models.CharField(max_length=256, blank=True)
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=8, default='INR')
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.CREATED,
    )
    module_slug = models.SlugField(max_length=100)
    source_slug = models.SlugField(max_length=100, blank=True)
    module_title = models.CharField(max_length=200)
    answers = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    overall_score = models.FloatField(null=True, blank=True)
    correct_count = models.PositiveIntegerField(null=True, blank=True)
    total_questions = models.PositiveIntegerField(null=True, blank=True)
    client_completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['user', 'created_at']),
        ]

    def __str__(self):
        return f'{self.user.email} — {self.module_title} — {self.status}'
