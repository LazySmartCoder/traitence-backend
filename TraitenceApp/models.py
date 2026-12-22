import uuid

from django.conf import settings
from django.db import models


def new_report_uid() -> str:
    return f"TR-{uuid.uuid4().hex[:12].upper()}"


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    username = models.SlugField(max_length=40, unique=True, null=True, blank=True)
    name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    mobile = models.CharField(max_length=20, blank=True)
    avatar = models.URLField(blank=True)
    subscribed = models.BooleanField(default=False)
    show_public_details = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.email or self.user.username


class ModuleReport(models.Model):
    user_profile = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name='%(class)s_reports',
    )
    report_uid = models.CharField(
        max_length=20,
        unique=True,
        editable=False,
        default=new_report_uid,
    )
    parameters = models.JSONField(default=list, blank=True)
    insights = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True)
    report = models.JSONField(default=dict, blank=True)
    timing = models.JSONField(default=dict, blank=True)
    questions = models.JSONField(default=list, blank=True)
    answers = models.JSONField(default=dict, blank=True)
    question_insights = models.JSONField(default=list, blank=True)
    archetype = models.JSONField(default=dict, blank=True)
    historical_figure = models.JSONField(default=dict, blank=True)
    media_urls = models.JSONField(default=dict, blank=True)
    overall_score = models.FloatField(null=True, blank=True)
    upvotes = models.PositiveIntegerField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.report_uid}:{self.user_profile_id}:{self.overall_score}'


class AMReport(ModuleReport):
    achievement_drive = models.FloatField(null=True, blank=True)
    intrinsic_motivation = models.FloatField(null=True, blank=True)
    external_recognition_orientation = models.FloatField(null=True, blank=True)
    goal_clarity = models.FloatField(null=True, blank=True)
    growth_orientation = models.FloatField(null=True, blank=True)
    persistence_of_motivation = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_am_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class BAReport(ModuleReport):
    habit_formation = models.FloatField(null=True, blank=True)
    initiative = models.FloatField(null=True, blank=True)
    follow_through = models.FloatField(null=True, blank=True)
    feedback_response = models.FloatField(null=True, blank=True)
    interpersonal_conduct = models.FloatField(null=True, blank=True)
    routine_monitoring = models.FloatField(null=True, blank=True)
    adaptability = models.FloatField(null=True, blank=True)
    resource_use = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_ba_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class CAReport(ModuleReport):
    honesty = models.FloatField(null=True, blank=True)
    integrity = models.FloatField(null=True, blank=True)
    fairness = models.FloatField(null=True, blank=True)
    compassion = models.FloatField(null=True, blank=True)
    humility = models.FloatField(null=True, blank=True)
    respect = models.FloatField(null=True, blank=True)
    accountability = models.FloatField(null=True, blank=True)
    moral_courage = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_ca_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class CLOReport(ModuleReport):
    work_life_integration = models.FloatField(null=True, blank=True)
    autonomy_orientation = models.FloatField(null=True, blank=True)
    learning_and_mastery = models.FloatField(null=True, blank=True)
    stability_orientation = models.FloatField(null=True, blank=True)
    contribution_orientation = models.FloatField(null=True, blank=True)
    career_exploration = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_clo_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class CQReport(ModuleReport):
    creative_curiosity = models.FloatField(null=True, blank=True)
    idea_fluency = models.FloatField(null=True, blank=True)
    originality_orientation = models.FloatField(null=True, blank=True)
    flexibility = models.FloatField(null=True, blank=True)
    elaboration = models.FloatField(null=True, blank=True)
    experimentation = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_cq_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class CSEReport(ModuleReport):
    self_worth = models.FloatField(null=True, blank=True)
    self_trust = models.FloatField(null=True, blank=True)
    task_confidence = models.FloatField(null=True, blank=True)
    social_confidence = models.FloatField(null=True, blank=True)
    assertiveness = models.FloatField(null=True, blank=True)
    feedback_security = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_cse_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class DMAReport(ModuleReport):
    problem_definition = models.FloatField(null=True, blank=True)
    evidence_evaluation = models.FloatField(null=True, blank=True)
    bias_awareness = models.FloatField(null=True, blank=True)
    tradeoff_awareness = models.FloatField(null=True, blank=True)
    uncertainty_management = models.FloatField(null=True, blank=True)
    implementation_review = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_dma_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class DPTReport(ModuleReport):
    strategic_manipulation = models.FloatField(null=True, blank=True)
    entitlement_and_admiration = models.FloatField(null=True, blank=True)
    callousness_and_disregard = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_dpt_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class DSCReport(ModuleReport):
    impulse_regulation = models.FloatField(null=True, blank=True)
    delayed_gratification = models.FloatField(null=True, blank=True)
    goal_adherence = models.FloatField(null=True, blank=True)
    routine_reliability = models.FloatField(null=True, blank=True)
    self_monitoring = models.FloatField(null=True, blank=True)
    environment_design = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_dsc_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class EMReport(ModuleReport):
    opportunity_recognition = models.FloatField(null=True, blank=True)
    customer_discovery = models.FloatField(null=True, blank=True)
    experimentation = models.FloatField(null=True, blank=True)
    commercial_awareness = models.FloatField(null=True, blank=True)
    risk_judgment = models.FloatField(null=True, blank=True)
    resourcefulness = models.FloatField(null=True, blank=True)
    execution = models.FloatField(null=True, blank=True)
    learning_orientation = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_em_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class EQReport(ModuleReport):
    self_awareness = models.FloatField(null=True, blank=True)
    emotion_regulation = models.FloatField(null=True, blank=True)
    emotion_understanding = models.FloatField(null=True, blank=True)
    emotional_boundaries = models.FloatField(null=True, blank=True)
    emotional_expression = models.FloatField(null=True, blank=True)
    empathy = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_eq_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class FAReport(ModuleReport):
    sustained_attention = models.FloatField(null=True, blank=True)
    distraction_management = models.FloatField(null=True, blank=True)
    task_switching = models.FloatField(null=True, blank=True)
    attention_monitoring = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_fa_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class LPReport(ModuleReport):
    direction_setting = models.FloatField(null=True, blank=True)
    delegation = models.FloatField(null=True, blank=True)
    coaching = models.FloatField(null=True, blank=True)
    inclusive_communication = models.FloatField(null=True, blank=True)
    team_conflict = models.FloatField(null=True, blank=True)
    decision_ownership = models.FloatField(null=True, blank=True)
    ethical_leadership = models.FloatField(null=True, blank=True)
    adaptation = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_lp_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class MRReport(ModuleReport):
    recovery = models.FloatField(null=True, blank=True)
    persistence = models.FloatField(null=True, blank=True)
    adaptive_coping = models.FloatField(null=True, blank=True)
    flexible_goals = models.FloatField(null=True, blank=True)
    constructive_appraisal = models.FloatField(null=True, blank=True)
    support_utilization = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_mr_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class PAReport(ModuleReport):
    openness = models.FloatField(null=True, blank=True)
    conscientiousness = models.FloatField(null=True, blank=True)
    extraversion = models.FloatField(null=True, blank=True)
    agreeableness = models.FloatField(null=True, blank=True)
    neuroticism = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_pa_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class PSYReport(ModuleReport):
    agency = models.FloatField(null=True, blank=True)
    cognitive_flexibility = models.FloatField(null=True, blank=True)
    emotional_awareness = models.FloatField(null=True, blank=True)
    self_reflection = models.FloatField(null=True, blank=True)
    uncertainty_comfort = models.FloatField(null=True, blank=True)
    self_acceptance = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_psy_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class RIReport(ModuleReport):
    trust_building = models.FloatField(null=True, blank=True)
    emotional_responsiveness = models.FloatField(null=True, blank=True)
    communication = models.FloatField(null=True, blank=True)
    conflict_repair = models.FloatField(null=True, blank=True)
    relationship_reflection = models.FloatField(null=True, blank=True)
    boundaries = models.FloatField(null=True, blank=True)
    appreciation = models.FloatField(null=True, blank=True)
    mutuality = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_ri_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class SMReport(ModuleReport):
    stress_recognition = models.FloatField(null=True, blank=True)
    practical_coping = models.FloatField(null=True, blank=True)
    boundary_management = models.FloatField(null=True, blank=True)
    rest_and_recovery = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_sm_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class SQReport(ModuleReport):
    social_awareness = models.FloatField(null=True, blank=True)
    social_navigation = models.FloatField(null=True, blank=True)
    communication_adaptability = models.FloatField(null=True, blank=True)
    conflict_navigation = models.FloatField(null=True, blank=True)
    reciprocity = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_sq_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class IQReport(ModuleReport):
    traitence_iq = models.FloatField(null=True, blank=True)
    numerical_reasoning = models.FloatField(null=True, blank=True)
    logical_reasoning = models.FloatField(null=True, blank=True)
    verbal_reasoning = models.FloatField(null=True, blank=True)
    abstract_reasoning = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'traitence_iq_reports'

    def __str__(self) -> str:
        return f'{self.user_profile_id}:{self.overall_score}'


class ChatSession(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='chat_sessions',
    )
    title = models.CharField(max_length=200, blank=True)
    module_code = models.CharField(max_length=8, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        indexes = [models.Index(fields=['user', '-updated_at'])]

    def __str__(self) -> str:
        return self.title or f'Chat {self.pk}'


class ChatMessage(models.Model):
    class Role(models.TextChoices):
        USER = 'user', 'User'
        ASSISTANT = 'assistant', 'Assistant'

    session = models.ForeignKey(
        ChatSession,
        on_delete=models.CASCADE,
        related_name='messages',
    )
    role = models.CharField(max_length=16, choices=Role.choices)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        indexes = [models.Index(fields=['session', 'created_at'])]

    def __str__(self) -> str:
        return f'{self.session_id}:{self.role}:{self.content[:24]}'
