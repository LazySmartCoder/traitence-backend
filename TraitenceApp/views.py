import uuid
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    AnswerOption,
    AssessmentAttempt,
    AssessmentModule,
    AssessmentSubmission,
    PaymentOrder,
    PublicUser,
    Question,
    QuestionResponse,
    Trait,
)
from .permissions import IsAttemptOwner
from .serializers import (
    AnswerInputSerializer,
    AssessmentSubmissionCreateSerializer,
    AssessmentSubmissionSerializer,
    AttemptProgressSerializer,
    AttemptSummarySerializer,
    BulkAnswerSerializer,
    ModuleDetailSerializer,
    ModuleListSerializer,
    QuestionResponsePublicSerializer,
    QuestionSerializer,
    ResultDetailSerializer,
    TraitSerializer,
)
from .services.entitlements import user_can_view_detailed
from .services.razorpay import (
    RazorpayError,
    create_order as create_razorpay_order,
    key_id as razorpay_key_id,
    verify_signature as verify_razorpay_signature,
)
from .services.scoring import (
    refresh_attempt_progress,
    score_attempt,
    score_response_payload,
)


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Legacy demo API (preserved from the original scaffold).
# ---------------------------------------------------------------------------
@extend_schema(exclude=True)
@api_view(['GET'])
@permission_classes([AllowAny])
def api_root(request):
    return Response({'message': 'Welcome to the Traitence API'})


class TraitViewSet(viewsets.ModelViewSet):
    queryset = Trait.objects.all()
    serializer_class = TraitSerializer
    permission_classes = [AllowAny]


class ScopedThrottleMixin:
    """Assign a DRF throttle scope per action while keeping global throttles."""

    throttle_scope_map: dict[str, str] = {}

    def get_throttles(self):
        scope = self.throttle_scope_map.get(getattr(self, 'action', None))
        if scope:
            self.throttle_scope = scope
        return super().get_throttles()


class AssessmentModuleViewSet(ScopedThrottleMixin, viewsets.ReadOnlyModelViewSet):
    queryset = (
        AssessmentModule.objects.filter(is_active=True)
        .prefetch_related('dimensions')
        .order_by('order', 'id')
    )
    lookup_field = 'slug'
    permission_classes = [AllowAny]
    serializer_class = ModuleListSerializer
    throttle_scope_map = {'start': 'start'}

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return ModuleDetailSerializer
        return ModuleListSerializer

    @action(detail=True, methods=['get'])
    def questions(self, request, slug=None):
        module = self.get_object()
        queryset = (
            module.questions.filter(is_active=True)
            .select_related('dimension')
            .prefetch_related('options')
            .order_by('order', 'id')
        )
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = QuestionSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(QuestionSerializer(queryset, many=True).data)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def start(self, request, slug=None):
        module = self.get_object()
        question_count = module.questions.filter(is_active=True).count()
        if question_count == 0:
            return Response(
                {'detail': 'This module has no active questions.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        attempt = AssessmentAttempt.objects.create(
            user=request.user,
            module=module,
            version=module.version,
            total_question_count=question_count,
            metadata={
                'client': request.META.get('HTTP_USER_AGENT', '')[:255],
            },
        )
        return Response(
            AttemptProgressSerializer(attempt).data,
            status=status.HTTP_201_CREATED,
        )


class AssessmentAttemptViewSet(
    ScopedThrottleMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = AttemptProgressSerializer
    permission_classes = [IsAuthenticated, IsAttemptOwner]
    throttle_scope_map = {
        'answer': 'answer',
        'answers': 'answer',
        'submit': 'submit',
    }
    lookup_field = 'id'
    lookup_value_regex = '[0-9a-fA-F-]{36}'

    def get_queryset(self):
        queryset = AssessmentAttempt.objects.select_related(
            'module',
            'version',
        )
        user = getattr(self.request, 'user', None)
        if user is None or not user.is_authenticated:
            return queryset.none()
        if not user.is_staff:
            queryset = queryset.filter(user=user)
        return queryset

    @staticmethod
    def _get_result(attempt):
        try:
            return attempt.result
        except ObjectDoesNotExist:
            return None

    @staticmethod
    def _save_answer(attempt, answer):
        question = answer['question']
        payload = score_response_payload(
            question,
            option=answer.get('option'),
            numeric_value=answer.get('resolved_value'),
            text_value=answer.get('text', ''),
        )
        return QuestionResponse.objects.update_or_create(
            attempt=attempt,
            question=question,
            defaults=payload,
        )[0]

    def _ensure_in_progress(self, attempt):
        if attempt.is_submitted:
            raise ValidationError(
                {'detail': 'This attempt has already been submitted and is read-only.'},
            )

    @action(detail=True, methods=['post'])
    def answer(self, request, id=None):
        attempt = self.get_object()
        self._ensure_in_progress(attempt)

        serializer = AnswerInputSerializer(
            data=request.data,
            context={'attempt': attempt, 'request': request},
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            response = self._save_answer(attempt, serializer.validated_data)
            refresh_attempt_progress(attempt)

        return Response(
            {
                'response': QuestionResponsePublicSerializer(response).data,
                'attempt': AttemptProgressSerializer(attempt).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'])
    def answers(self, request, id=None):
        attempt = self.get_object()
        self._ensure_in_progress(attempt)

        serializer = BulkAnswerSerializer(
            data=request.data,
            context={'attempt': attempt, 'request': request},
        )
        serializer.is_valid(raise_exception=True)

        saved = []
        with transaction.atomic():
            for answer in serializer.validated_data['answers']:
                saved.append(self._save_answer(attempt, answer))
            refresh_attempt_progress(attempt)

        return Response(
            {
                'saved': len(saved),
                'responses': QuestionResponsePublicSerializer(saved, many=True).data,
                'attempt': AttemptProgressSerializer(attempt).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'])
    def submit(self, request, id=None):
        attempt = self.get_object()

        if attempt.is_submitted:
            result = self._get_result(attempt)
            return Response(
                {
                    'detail': 'This assessment attempt has already been submitted.',
                    'status': attempt.status,
                    'result_available': result is not None,
                },
                status=status.HTTP_409_CONFLICT,
            )

        if not attempt.responses.exists():
            return Response(
                {'detail': 'Answer at least one question before submitting.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = score_attempt(attempt)

        if user_can_view_detailed(attempt, request.user):
            return Response(
                ResultDetailSerializer(result).data,
                status=status.HTTP_200_OK,
            )

        return Response(
            AttemptSummarySerializer(
                attempt,
                context={'request': request},
            ).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['get'])
    def results(self, request, id=None):
        attempt = self.get_object()
        result = self._get_result(attempt)
        if result is None:
            return Response(
                {'detail': 'Results are not available until the attempt is submitted.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not user_can_view_detailed(attempt, request.user):
            return Response(
                {
                    'detail': (
                        'Detailed results require an active entitlement. '
                        'Use the summary endpoint for a free preview.'
                    ),
                    'requires_entitlement': True,
                },
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        return Response(ResultDetailSerializer(result).data)

    @action(detail=True, methods=['get'])
    def summary(self, request, id=None):
        attempt = self.get_object()
        result = self._get_result(attempt)
        if result is None:
            return Response(
                {'detail': 'Results are not available until the attempt is submitted.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            AttemptSummarySerializer(
                attempt,
                context={'request': request},
            ).data,
        )

    @action(detail=False, methods=['get'])
    def history(self, request):
        queryset = self.get_queryset().select_related('module').order_by(
            '-started_at',
        )
        module_slug = request.query_params.get('module')
        if module_slug:
            queryset = queryset.filter(module__slug=module_slug)

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = AttemptProgressSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(AttemptProgressSerializer(queryset, many=True).data)


class PaymentOrderCreateView(APIView):
    """Create a Razorpay order and hold the completed result until payment."""

    permission_classes = [AllowAny]
    throttle_scope = 'submit'

    @extend_schema(exclude=True)
    def post(self, request):
        serializer = AssessmentSubmissionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        email = data['email'].strip().lower()
        user, _ = PublicUser.objects.get_or_create(email=email)

        source_slug = (data.get('source_slug') or '').strip()
        module = None
        if source_slug:
            module = AssessmentModule.objects.filter(slug=source_slug).first()
        if module is None:
            module = AssessmentModule.objects.filter(slug=data['module_slug']).first()

        result = data['result']
        correct = result.get('correct') if isinstance(result.get('correct'), dict) else {}
        completed_ms = data.get('client_completed_at')
        completed_at = (
            datetime.fromtimestamp(completed_ms / 1000, tz=dt_timezone.utc)
            if completed_ms
            else None
        )
        module_title = (
            data.get('module_title')
            or (module.title if module else data['module_slug'])
        )[:200]

        try:
            razorpay_order = create_razorpay_order(
                amount_paise=settings.REPORT_PRICE_PAISE,
                receipt=f'traitence-{uuid.uuid4().hex[:24]}',
                notes={'email': email, 'module': data['module_slug']},
            )
        except RazorpayError as exc:
            return Response(
                {'detail': str(exc)},
                status=getattr(exc, 'status_code', status.HTTP_502_BAD_GATEWAY),
            )

        order = PaymentOrder.objects.create(
            user=user,
            module=module,
            razorpay_order_id=razorpay_order['id'],
            amount_paise=razorpay_order.get('amount', settings.REPORT_PRICE_PAISE),
            currency=razorpay_order.get('currency', 'INR'),
            module_slug=data['module_slug'],
            source_slug=source_slug or (module.slug if module else ''),
            module_title=module_title,
            answers=data.get('answers') or {},
            result=result,
            overall_score=_as_float(result.get('overall')),
            correct_count=correct.get('right'),
            total_questions=correct.get('total'),
            client_completed_at=completed_at,
        )

        return Response(
            {
                'order_id': order.razorpay_order_id,
                'amount': order.amount_paise,
                'currency': order.currency,
                'key_id': razorpay_key_id(),
                'name': 'Traitence',
                'description': module_title,
                'prefill': {'email': email},
            },
            status=status.HTTP_201_CREATED,
        )


class PaymentVerifyView(APIView):
    """Verify the Razorpay signature, then reveal and store the result."""

    permission_classes = [AllowAny]
    throttle_scope = 'submit'

    @extend_schema(exclude=True)
    def post(self, request):
        order_id = (request.data.get('razorpay_order_id') or '').strip()
        payment_id = (request.data.get('razorpay_payment_id') or '').strip()
        signature = (request.data.get('razorpay_signature') or '').strip()

        if not order_id or not payment_id or not signature:
            return Response(
                {'detail': 'Payment verification details are incomplete.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            order = (
                PaymentOrder.objects.select_for_update()
                .select_related('user', 'module')
                .filter(razorpay_order_id=order_id)
                .first()
            )
            if order is None:
                return Response(
                    {'detail': 'Payment order not found.'},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if order.status == PaymentOrder.Status.PAID:
                submission = order.submission
                return Response(
                    {
                        'success': True,
                        'already_paid': True,
                        'email': order.user.email,
                        'submission_id': submission.id if submission else None,
                    },
                    status=status.HTTP_200_OK,
                )

            try:
                valid = verify_razorpay_signature(
                    order_id=order_id,
                    payment_id=payment_id,
                    signature=signature,
                )
            except RazorpayError as exc:
                return Response(
                    {'detail': str(exc)},
                    status=getattr(
                        exc,
                        'status_code',
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                    ),
                )

            if not valid:
                order.status = PaymentOrder.Status.FAILED
                order.save(update_fields=['status'])
                return Response(
                    {'detail': 'Payment signature could not be verified.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            submission = AssessmentSubmission.objects.create(
                user=order.user,
                module=order.module,
                module_slug=order.module_slug,
                source_slug=order.source_slug,
                module_title=order.module_title,
                answers=order.answers,
                result=order.result,
                overall_score=order.overall_score,
                correct_count=order.correct_count,
                total_questions=order.total_questions,
                client_completed_at=order.client_completed_at,
            )

            order.status = PaymentOrder.Status.PAID
            order.razorpay_payment_id = payment_id
            order.razorpay_signature = signature
            order.paid_at = timezone.now()
            order.submission = submission
            order.save(
                update_fields=[
                    'status',
                    'razorpay_payment_id',
                    'razorpay_signature',
                    'paid_at',
                    'submission',
                ],
            )

        return Response(
            {
                'success': True,
                'already_paid': False,
                'email': order.user.email,
                'submission_id': submission.id,
            },
            status=status.HTTP_200_OK,
        )
