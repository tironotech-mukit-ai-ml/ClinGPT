"""
watch_monitor_service.py
────────────────────────
"Please wear the watch" alert.

The sensor-webhook calls record_reading() for every request, which remembers
when the last valid pulse arrived and which FCM token to use. A scheduled job
runs `manage.py check_missing_pulse` every minute, which calls
send_missing_pulse_alerts(): any device with no valid pulse for
PULSE_MISSING_MINUTES + PULSE_GRACE_SECONDS gets one push, "Please wear the
watch."

One alert per gap: after it is sent, nothing more is sent for that device until
a newer pulse arrives and then stops again.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.clin_gpt.models import DeviceWatchStatus

logger = logging.getLogger(__name__)


def record_reading(device_id, fcm_token=None, patient_id=None, has_pulse=False, now=None):
    now = now or timezone.now()
    fcm_token = (fcm_token or '').strip()
    patient_id = '' if patient_id is None else str(patient_id)

    updates = {}
    if fcm_token:
        updates['fcm_token'] = fcm_token
    if patient_id:
        updates['patient_id'] = patient_id

    if has_pulse:
        updates['last_pulse_at'] = now
        DeviceWatchStatus.objects.update_or_create(device_id=str(device_id), defaults=updates)
    elif updates:
        DeviceWatchStatus.objects.filter(device_id=str(device_id)).update(
            updated_at=now, **updates
        )


def _missing_threshold(now):
    seconds = settings.PULSE_MISSING_MINUTES * 60 + settings.PULSE_GRACE_SECONDS
    return now - timedelta(seconds=seconds)


def _needs_alert(row, threshold):
    return bool(
        row.fcm_token
        and row.last_pulse_at <= threshold
        and (row.last_wear_alert_at is None or row.last_wear_alert_at < row.last_pulse_at)
    )


def send_missing_pulse_alerts(now=None):
    from .notification_service import send_wear_watch_alert

    now = now or timezone.now()
    threshold = _missing_threshold(now)
    oldest = now - timedelta(hours=settings.WEAR_ALERT_MAX_AGE_HOURS)

    candidate_ids = list(
        DeviceWatchStatus.objects
        .filter(last_pulse_at__lte=threshold, last_pulse_at__gte=oldest)
        .exclude(fcm_token='')
        .filter(Q(last_wear_alert_at__isnull=True) | Q(last_wear_alert_at__lt=F('last_pulse_at')))
        .values_list('pk', flat=True)
    )

    summary = {'checked': len(candidate_ids), 'sent': 0, 'failed': 0, 'stale_token': 0}

    for pk in candidate_ids:
        try:
            with transaction.atomic():
                row = (DeviceWatchStatus.objects.select_for_update(skip_locked=True)
                       .filter(pk=pk).first())
                if row is None or not _needs_alert(row, threshold):
                    continue

                patient_ref = f"patient_id={row.patient_id}" if row.patient_id else None
                result = send_wear_watch_alert(row.fcm_token, patient_ref=patient_ref)

                if result.get('sent'):
                    row.last_wear_alert_at = now
                    row.save(update_fields=['last_wear_alert_at', 'updated_at'])
                    summary['sent'] += 1
                    logger.info(f"[WearAlert] sent device_id={row.device_id}")
                elif result.get('stale_token'):
                    row.fcm_token = ''
                    row.save(update_fields=['fcm_token', 'updated_at'])
                    summary['stale_token'] += 1
                    logger.warning(f"[WearAlert] stale token cleared device_id={row.device_id}")
                else:
                    summary['failed'] += 1
                    logger.error(
                        f"[WearAlert] send failed device_id={row.device_id}: {result.get('error')}"
                    )
        except Exception:
            summary['failed'] += 1
            logger.exception(f"[WearAlert] unexpected error for device pk={pk}")

    return summary
