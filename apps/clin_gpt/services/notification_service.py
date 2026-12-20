"""
Notification Service - Sends Firebase Cloud Messaging push notifications
Used to alert the mobile team when a clinical analysis returns risk_level='critical'.
"""
import os
import logging

import firebase_admin
from firebase_admin import credentials, exceptions, messaging

logger = logging.getLogger(__name__)

_firebase_app = None


def _get_firebase_app():
    """Lazily initialize the Firebase app (singleton)."""
    global _firebase_app
    if _firebase_app is None:
        cred_path = os.getenv('FIREBASE_CREDENTIALS_PATH', 'firebase-service-account.json')
        cred = credentials.Certificate(cred_path)
        _firebase_app = firebase_admin.initialize_app(cred)
    return _firebase_app

def _firebase_init_error():
    """Return None if Firebase is ready, otherwise a short error string."""
    try:
        _get_firebase_app()
    except Exception as e:
        # Only the OS reason or exception type, never anything from the file
        reason = getattr(e, 'strerror', None) or type(e).__name__
        error = f"firebase_init_failed: {reason}"
        logger.error(error)
        return error
    return None





def send_alert_to_token(fcm_token: str, summary: str, risk_level: str, patient_ref: str = None):
    """
    Send a push notification to a single specific device token.
    Detects stale/invalid tokens (NotRegistered) so the caller can clean them up.
    """
    if not fcm_token:
        logger.warning("send_alert_to_token called with no token — skipping send")
        return {'sent': 0, 'failed': 0, 'skipped': True, 'reason': 'no_token'}

    init_error = _firebase_init_error()
    if init_error:
        return {'sent': 0, 'failed': 1, 'error': init_error}

    from .alert_advice_service import FALLBACK_ADVICE

    # The push goes to the patient's own phone, so the wording says "your".
    title = "🚨 Your reading is critical" if risk_level == "critical" else "⚠️ Your reading needs attention"
    body = summary[:150] if summary else FALLBACK_ADVICE.get(risk_level, FALLBACK_ADVICE["warning"])

    message = messaging.Message(
        notification=messaging.Notification(title=title, body=body),
        data={
            'risk_level': risk_level,
            'patient_ref': patient_ref or '',
        },
        token=fcm_token,
    )

    try:
        response = messaging.send(message)
        logger.info(f"Push notification sent to token, message_id={response}")
        return {'sent': 1, 'failed': 0, 'message_id': response}
    except messaging.UnregisteredError:
        logger.warning(f"FCM token is stale (NotRegistered): {fcm_token[:20]}...")
        return {'sent': 0, 'failed': 1, 'stale_token': True, 'error': 'NotRegistered'}
    except Exception as e:
        logger.error(f"Failed to send push notification to token: {str(e)}")
        return {'sent': 0, 'failed': 1, 'error': str(e)}



def send_wear_watch_alert(fcm_token: str, patient_ref: str = None):
    """
    Tell the patient's phone that no pulse has arrived: "Please wear the watch."
    The data payload carries alert_type='wear_watch' so the app can tell this
    push apart from a vitals alert (which carries risk_level instead).
    Returns the same result dict as send_alert_to_token.
    """
    if not fcm_token:
        logger.warning("send_wear_watch_alert called with no token — skipping send")
        return {'sent': 0, 'failed': 0, 'skipped': True, 'reason': 'no_token'}

    init_error = _firebase_init_error()
    if init_error:
        return {'sent': 0, 'failed': 1, 'error': init_error}

    message = messaging.Message(
        notification=messaging.Notification(
            title="⌚ Watch not detected",
            body="Please wear the watch.",
        ),
        data={
            'alert_type': 'wear_watch',
            'patient_ref': patient_ref or '',
        },
        token=fcm_token,
    )

    try:
        response = messaging.send(message)
        logger.info(f"Wear-watch push sent, message_id={response}")
        return {'sent': 1, 'failed': 0, 'message_id': response}
    except (messaging.UnregisteredError, exceptions.InvalidArgumentError):
        logger.warning(f"FCM token is stale or invalid: {fcm_token[:20]}...")
        return {'sent': 0, 'failed': 1, 'stale_token': True, 'error': 'NotRegistered'}
    except Exception as e:
        logger.error(f"Failed to send wear-watch push: {str(e)}")
        return {'sent': 0, 'failed': 1, 'error': str(e)}
