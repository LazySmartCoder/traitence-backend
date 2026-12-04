from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from TraitenceApp.models import AssessmentAttempt, AssessmentEntitlement


class Command(BaseCommand):
    help = 'Grant or revoke a detailed-results entitlement for an assessment attempt.'

    def add_arguments(self, parser):
        parser.add_argument('--attempt', required=True, help='Assessment attempt UUID.')
        parser.add_argument(
            '--product-code',
            default='detailed_report',
            help='Entitlement product code (default: detailed_report).',
        )
        parser.add_argument(
            '--days',
            type=int,
            default=None,
            help='Optional validity in days from now.',
        )
        parser.add_argument(
            '--revoke',
            action='store_true',
            help='Deactivate the entitlement instead of granting it.',
        )

    def handle(self, *args, **options):
        try:
            attempt = AssessmentAttempt.objects.get(id=options['attempt'])
        except (AssessmentAttempt.DoesNotExist, ValueError):
            raise CommandError('Assessment attempt not found.')

        if options['revoke']:
            updated = AssessmentEntitlement.objects.filter(
                attempt=attempt,
            ).update(is_active=False)
            if not updated:
                raise CommandError('No entitlement exists for this attempt.')
            self.stdout.write(self.style.SUCCESS('Entitlement revoked.'))
            return

        expires_at = None
        if options['days'] is not None:
            expires_at = timezone.now() + timedelta(days=options['days'])

        entitlement, created = AssessmentEntitlement.objects.update_or_create(
            attempt=attempt,
            defaults={
                'user': attempt.user,
                'product_code': options['product_code'],
                'is_active': True,
                'expires_at': expires_at,
            },
        )
        action = 'created' if created else 'updated'
        self.stdout.write(
            self.style.SUCCESS(
                f'Entitlement {action} for attempt {attempt.id} '
                f'({entitlement.product_code}).',
            ),
        )
