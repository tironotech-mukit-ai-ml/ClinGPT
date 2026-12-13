"""
Shared-secret authentication for ClinGPT endpoints.
"""
import functools
import hmac

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response


def require_webhook_secret(view_func):
    """
    Require the X-Webhook-Secret header to match settings.WEBHOOK_SHARED_SECRET.

    Fails closed: if the setting is empty or unset, every request is rejected.
    A missing or wrong header gets the same generic 401. The header value and
    the secret are never logged.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        expected = (getattr(settings, 'WEBHOOK_SHARED_SECRET', '') or '').encode('utf-8')
        provided = (request.headers.get('X-Webhook-Secret') or '').encode('utf-8')
        if not expected or not hmac.compare_digest(provided, expected):
            return Response({
                'success': False,
                'message': 'Unauthorized'
            }, status=status.HTTP_401_UNAUTHORIZED)
        return view_func(request, *args, **kwargs)
    return wrapper