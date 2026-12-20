"""
python manage.py check_missing_pulse

Sends "Please wear the watch." to every device whose last valid pulse is older
than PULSE_MISSING_MINUTES + PULSE_GRACE_SECONDS. Run it every minute from a
scheduler (cron). Safe to run more than once at the same time.
"""
from django.core.management.base import BaseCommand

from apps.clin_gpt.services.watch_monitor_service import send_missing_pulse_alerts


class Command(BaseCommand):
    help = "Send 'Please wear the watch.' to devices that stopped sending pulse readings."

    def handle(self, *args, **options):
        summary = send_missing_pulse_alerts()
        self.stdout.write(
            f"checked={summary['checked']} sent={summary['sent']} "
            f"failed={summary['failed']} stale_token={summary['stale_token']}"
        )
