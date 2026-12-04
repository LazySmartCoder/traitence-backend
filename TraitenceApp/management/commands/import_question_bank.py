import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from TraitenceApp.services.importer import import_question_bank


class Command(BaseCommand):
    help = (
        'Idempotently import the Traitence master question bank text file. '
        'Re-running the command updates existing rows without duplicating them.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--file',
            dest='file',
            default=str(settings.ASSESSMENT_QUESTION_BANK_FILE),
            help='Path to the question bank text file.',
        )
        parser.add_argument(
            '--questionnaire-version',
            dest='version',
            default=settings.ASSESSMENT_DEFAULT_VERSION,
            help='Questionnaire version code (default: %(default)s).',
        )
        parser.add_argument(
            '--report',
            dest='report',
            default=str(Path(settings.BASE_DIR) / 'question_bank_import_report.json'),
            help='Where to write the JSON audit report.',
        )

    def handle(self, *args, **options):
        source = Path(options['file'])
        if not source.exists():
            raise CommandError(f'Question bank file not found: {source}')

        report = import_question_bank(source, version=options['version'])

        report_path = Path(options['report'])
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding='utf-8',
        )

        self.stdout.write(self.style.SUCCESS('Question bank import complete.'))
        self.stdout.write(
            f"  Version: {report['version']} "
            f"(checksum {report['checksum'][:12]}...)",
        )
        self.stdout.write(f"  Modules: {report['modules_total']}")
        self.stdout.write(
            f"  Questions: {report['questions_total']} "
            f"(created {report['questions_created']}, "
            f"updated {report['questions_updated']}, "
            f"excluded {report['questions_excluded']})",
        )
        self.stdout.write(f"  Options written: {report['options_written']}")
        self.stdout.write(
            f"  Issues: {report['issues_total']} "
            f"{report['issues_by_severity']}",
        )
        self.stdout.write(f"  Audit report: {report_path}")

        for module in report['per_module']:
            self.stdout.write(
                f"  - {module['order']:02d} {module['slug']}: "
                f"{module['questions']} questions "
                f"({module['dimensions']} dimensions, "
                f"{module['excluded_questions']} excluded)",
            )
