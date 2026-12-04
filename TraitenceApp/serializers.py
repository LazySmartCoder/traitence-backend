from rest_framework import serializers

from .models import (
    AnswerOption,
    AssessmentAttempt,
    AssessmentDimension,
    AssessmentModule,
    AssessmentResult,
    AssessmentSubmission,
    DimensionScore,
    Question,
    QuestionResponse,
    PublicUser,
    Trait,
)


class TraitSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trait
        fields = ['id', 'name', 'description', 'created_at']


class AnswerOptionPublicSerializer(serializers.ModelSerializer):
    """Public option representation. Never exposes ``is_correct``."""

    class Meta:
        model = AnswerOption
        fields = ['id', 'order', 'text', 'value']


class DimensionRefSerializer(serializers.ModelSerializer):
    question_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentDimension
        fields = [
            'id',
            'name',
            'order',
            'scoring_kind',
            'scale_label',
            'question_count',
        ]

    def get_question_count(self, obj) -> int:
        return obj.questions.filter(is_active=True).count()


class ModuleRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentModule
        fields = ['id', 'slug', 'display_code', 'title']


class ModuleListSerializer(serializers.ModelSerializer):
    question_count = serializers.SerializerMethodField()
    total_question_count = serializers.SerializerMethodField()
    dimension_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentModule
        fields = [
            'id',
            'slug',
            'display_code',
            'order',
            'title',
            'description',
            'estimated_duration_minutes',
            'question_count',
            'total_question_count',
            'dimension_count',
            'is_active',
        ]

    def get_question_count(self, obj) -> int:
        return obj.questions.filter(is_active=True).count()

    def get_total_question_count(self, obj) -> int:
        return obj.questions.count()

    def get_dimension_count(self, obj) -> int:
        return obj.dimensions.count()


class ModuleDetailSerializer(ModuleListSerializer):
    dimensions = DimensionRefSerializer(many=True, read_only=True)
    version = serializers.CharField(source='version.code', read_only=True, default=None)
    disclaimer = serializers.SerializerMethodField()

    class Meta(ModuleListSerializer.Meta):
        fields = ModuleListSerializer.Meta.fields + [
            'instructions',
            'dimensions',
            'version',
            'disclaimer',
        ]

    def get_disclaimer(self, obj) -> str:
        return (
            'Original draft items; not a validated psychometric instrument. '
            'No clinical diagnoses, IQ scores or population percentiles are produced.'
        )


class QuestionSerializer(serializers.ModelSerializer):
    options = AnswerOptionPublicSerializer(many=True, read_only=True)
    dimension = DimensionRefSerializer(read_only=True)

    class Meta:
        model = Question
        fields = [
            'id',
            'code',
            'order',
            'text',
            'question_type',
            'is_reverse_scored',
            'is_preference',
            'dimension',
            'options',
        ]


class QuestionResponsePublicSerializer(serializers.ModelSerializer):
    """Echo of a saved response. Never exposes correctness or raw scores."""

    question = serializers.IntegerField(source='question.id', read_only=True)
    question_code = serializers.CharField(source='question.code', read_only=True)

    class Meta:
        model = QuestionResponse
        fields = [
            'question',
            'question_code',
            'selected_option',
            'numeric_value',
            'text_value',
            'answered_at',
            'updated_at',
        ]


class AttemptProgressSerializer(serializers.ModelSerializer):
    module = ModuleRefSerializer(read_only=True)
    has_result = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = [
            'id',
            'module',
            'status',
            'started_at',
            'submitted_at',
            'scored_at',
            'answered_count',
            'total_question_count',
            'completion_ratio',
            'has_result',
        ]

    def get_has_result(self, obj) -> bool:
        return AssessmentResult.objects.filter(attempt=obj).exists()


class AnswerInputSerializer(serializers.Serializer):
    question = serializers.PrimaryKeyRelatedField(queryset=Question.objects.all())
    option = serializers.PrimaryKeyRelatedField(
        queryset=AnswerOption.objects.all(),
        required=False,
        allow_null=True,
    )
    value = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        max_value=5,
    )
    text = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=10000,
    )

    def validate(self, attrs):
        question = attrs['question']
        option = attrs.get('option')
        value = attrs.get('value')
        text = (attrs.get('text') or '').strip()
        attempt = self.context.get('attempt')

        if not question.is_active:
            raise serializers.ValidationError(
                {'question': 'This question is not active and cannot be answered.'},
            )
        if attempt is not None and question.module_id != attempt.module_id:
            raise serializers.ValidationError(
                {'question': 'Question does not belong to this assessment module.'},
            )

        if question.question_type == Question.QuestionType.MCQ:
            if option is None:
                raise serializers.ValidationError(
                    {'option': 'A valid option is required for this question.'},
                )
            if option.question_id != question.id:
                raise serializers.ValidationError(
                    {'option': 'Option does not belong to this question.'},
                )
            if value is not None or text:
                raise serializers.ValidationError(
                    'Provide only an option for single-choice questions.',
                )

        elif question.question_type in {
            Question.QuestionType.LIKERT,
            Question.QuestionType.PREFERENCE,
        }:
            if option is not None:
                if option.question_id != question.id:
                    raise serializers.ValidationError(
                        {'option': 'Option does not belong to this question.'},
                    )
                if value is not None and option.value != value:
                    raise serializers.ValidationError(
                        {'value': 'Value does not match the selected option.'},
                    )
            elif value is None:
                raise serializers.ValidationError(
                    {'value': 'A response value between 1 and 5 is required.'},
                )
            if text:
                raise serializers.ValidationError(
                    'Text responses are not accepted for scaled questions.',
                )

        else:
            if option is not None or value is not None:
                raise serializers.ValidationError(
                    'Open-ended questions accept only a text response.',
                )
            if not text:
                raise serializers.ValidationError(
                    {'text': 'A non-empty text response is required.'},
                )

        attrs['text'] = text
        attrs['resolved_value'] = (
            value if value is not None
            else (option.value if option is not None else None)
        )
        return attrs


class BulkAnswerSerializer(serializers.Serializer):
    answers = AnswerInputSerializer(many=True)

    def validate_answers(self, answers):
        if not answers:
            raise serializers.ValidationError('At least one answer is required.')
        seen = set()
        for answer in answers:
            question_id = answer['question'].id
            if question_id in seen:
                raise serializers.ValidationError(
                    'Duplicate answers for the same question are not allowed.',
                )
            seen.add(question_id)
        return answers


class DimensionScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = DimensionScore
        fields = [
            'name',
            'scoring_kind',
            'answered',
            'total',
            'completion_ratio',
            'raw_mean',
            'normalized_score',
            'status',
            'metadata',
        ]


class ResultDetailSerializer(serializers.ModelSerializer):
    attempt = serializers.UUIDField(source='attempt.id', read_only=True)
    module = ModuleRefSerializer(source='attempt.module', read_only=True)
    dimensions = DimensionScoreSerializer(
        source='dimension_scores',
        many=True,
        read_only=True,
    )
    disclaimer = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentResult
        fields = [
            'attempt',
            'module',
            'status',
            'objective_score',
            'objective_max',
            'objective_percentage',
            'self_report',
            'preference_profile',
            'creative_evaluation',
            'overall_completion_ratio',
            'engine_version',
            'is_final',
            'computed_at',
            'dimensions',
            'disclaimer',
        ]

    def get_disclaimer(self, obj) -> str:
        return (
            'Results describe self-reported tendencies and objective item '
            'performance only. They are not clinical diagnoses, IQ scores or '
            'population percentiles.'
        )


class AttemptSummarySerializer(serializers.ModelSerializer):
    attempt = serializers.UUIDField(source='id', read_only=True)
    module = ModuleRefSerializer(read_only=True)
    result_status = serializers.SerializerMethodField()
    overall_completion_ratio = serializers.SerializerMethodField()
    objective_percentage = serializers.SerializerMethodField()
    preview_dimensions = serializers.SerializerMethodField()
    requires_entitlement = serializers.SerializerMethodField()
    message = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = [
            'attempt',
            'module',
            'status',
            'result_status',
            'answered_count',
            'total_question_count',
            'overall_completion_ratio',
            'objective_percentage',
            'preview_dimensions',
            'requires_entitlement',
            'message',
        ]

    def _result(self, obj):
        return getattr(obj, 'result', None)

    def get_result_status(self, obj) -> str | None:
        result = self._result(obj)
        return result.status if result else None

    def get_overall_completion_ratio(self, obj) -> float:
        result = self._result(obj)
        return result.overall_completion_ratio if result else obj.completion_ratio

    def get_objective_percentage(self, obj) -> float | None:
        result = self._result(obj)
        if result is None or result.objective_percentage is None:
            return None
        return float(result.objective_percentage)

    def get_preview_dimensions(self, obj) -> list:
        result = self._result(obj)
        if result is None:
            return []
        return [
            {
                'name': score.name,
                'status': score.status,
                'completion_ratio': score.completion_ratio,
            }
            for score in result.dimension_scores.all()
        ]

    def get_requires_entitlement(self, obj) -> bool:
        from .services.entitlements import user_can_view_detailed

        request = self.context.get('request')
        user = getattr(request, 'user', None)
        return not user_can_view_detailed(obj, user)

    def get_message(self, obj) -> str:
        from .services.entitlements import user_can_view_detailed

        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if user_can_view_detailed(obj, user):
            return 'Detailed results are available.'
        return 'This is a free preview. Detailed results require an active entitlement.'


class PublicUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = PublicUser
        fields = ['id', 'email', 'name', 'created_at', 'updated_at']
        read_only_fields = fields


class AssessmentSubmissionCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    module_slug = serializers.SlugField(max_length=100)
    source_slug = serializers.SlugField(
        max_length=100,
        required=False,
        allow_blank=True,
    )
    module_title = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
    )
    answers = serializers.JSONField(required=False)
    result = serializers.JSONField()
    client_completed_at = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=0,
    )

    def validate_answers(self, value):
        if value in (None, ''):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError('Answers must be an object.')
        return value

    def validate_result(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('Result must be an object.')
        return value


class AssessmentSubmissionSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source='user.email', read_only=True)

    class Meta:
        model = AssessmentSubmission
        fields = [
            'id',
            'email',
            'module_slug',
            'source_slug',
            'module_title',
            'overall_score',
            'correct_count',
            'total_questions',
            'answers',
            'result',
            'client_completed_at',
            'created_at',
        ]
        read_only_fields = fields

