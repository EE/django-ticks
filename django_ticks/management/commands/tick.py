from django.core.management.base import BaseCommand

from django_ticks.models import run


class Command(BaseCommand):
    help = "Run the jobs that are due, then exit. Pass --forever to keep going."

    def add_arguments(self, parser):
        parser.add_argument(
            '--forever',
            action='store_true',
            help='Keep running: sleep until the next job is due instead of exiting',
        )

    def handle(self, *args, **options):
        run(blocking=options['forever'])
