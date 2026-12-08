"""Tests for push notification delivery status. Firebase is fully mocked."""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from apps.clin_gpt import views
from apps.clin_gpt.services import notification_service as ns

MISSING_FILE = FileNotFoundError(2, 'No such file or directory')


class FirebaseMockMixin:
    def setUp(self):
        self.mocks = {}
        for name in ('firebase_admin', 'credentials', 'messaging'):
            patcher = patch.object(ns, name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.mocks['messaging'].UnregisteredError = type('UnregisteredError', (Exception,), {})
        self.mocks['messaging'].send.return_value = 'msg-1'
        # Reset the cached Firebase app so every test initialises it again
        patcher = patch.object(ns, '_firebase_app', None)
        patcher.start()
        self.addCleanup(patcher.stop)


class NotificationServiceTests(FirebaseMockMixin, SimpleTestCase):
    def test_missing_credentials_file(self):
        self.mocks['credentials'].Certificate.side_effect = MISSING_FILE
        with self.assertLogs(ns.logger, level='ERROR'):
            result = ns.send_alert_to_token('token', 'summary', 'critical')
        self.assertEqual(result['sent'], 0)
        self.assertEqual(result['failed'], 1)
        self.assertTrue(result['error'].startswith('firebase_init_failed'))
        self.mocks['messaging'].send.assert_not_called()

    def test_successful_send(self):
        result = ns.send_alert_to_token('token', 'summary', 'critical')
        self.assertEqual(result, {'sent': 1, 'failed': 0, 'message_id': 'msg-1'})


@override_settings(WEBHOOK_SHARED_SECRET='test-secret')
class SensorWebhookStatusTests(FirebaseMockMixin, SimpleTestCase):
    def post(self, severity='critical', token='token'):
        with patch('apps.clin_gpt.services.rule_engine_service.RuleEngineService.evaluate',
                   return_value={'highest_severity': severity, 'alert_count': 1}), \
                patch('apps.clin_gpt.services.alert_advice_service.generate_alert_advice',
                      return_value={'text': 'Seek care now.', 'source': 'fallback'}):
            request = APIRequestFactory().post(
                '/api/v1/clin-gpt/sensor-webhook/',
                {'device_id': '9090', 'fcm_token': token, 'heart_rate': 155, 'spo2': 97,
                 'temperature_f': 98.6, 'systolic_bp': 140, 'diastolic_bp': 90},
                format='json', HTTP_X_WEBHOOK_SECRET='test-secret')
            response = views.sensor_webhook(request)
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_sent(self):
        data = self.post()
        self.assertEqual(data['notification_status'], 'sent')
        # The token from the request is the one Firebase receives
        self.assertEqual(self.mocks['messaging'].Message.call_args.kwargs['token'], 'token')
        self.assertIsNone(data['notification_error'])

    def test_failed_when_credentials_missing(self):
        self.mocks['credentials'].Certificate.side_effect = MISSING_FILE
        with self.assertLogs(views.logger, level='ERROR'):
            data = self.post()
        self.assertEqual(data['notification_status'], 'failed')
        self.assertIn('firebase_init_failed', data['notification_error'])

    def test_failed_when_send_errors(self):
        self.mocks['messaging'].send.side_effect = RuntimeError('FCM unavailable')
        data = self.post()
        self.assertEqual(data['notification_status'], 'failed')
        self.assertEqual(data['notification_error'], 'FCM unavailable')

    def test_skipped_without_token(self):
        self.assertEqual(self.post(token='')['notification_status'], 'skipped')

    def test_not_required_without_alert(self):
        self.assertEqual(self.post(severity='none')['notification_status'], 'not_required')

class AnalyzePatientNotificationTests(FirebaseMockMixin, SimpleTestCase):
    def post(self, token=None, severity='critical'):
        payload = {
            'age': 45, 'gender': 'Male', 'heart_rate': 155, 'spo2': 85, 'glucose': 140,
            'blood_pressure_systolic': 140, 'blood_pressure_diastolic': 90,
            'temperature': 98.6, 'cholesterol': 220, 'respiration_rate': 18,
            'symptoms': 'Chest discomfort', 'medical_history': 'Hypertension',
        }
        if token is not None:
            payload['fcm_token'] = token
        with patch('apps.clin_gpt.services.rule_engine_service.RuleEngineService.evaluate',
                   return_value={'highest_severity': severity, 'alert_count': 1}), \
                patch('apps.clin_gpt.services.alert_advice_service.generate_alert_advice',
                      return_value={'text': 'Seek care now.', 'source': 'fallback'}), \
                patch('apps.clin_gpt.views.check_rate_limit', return_value=False), \
                patch('apps.clin_gpt.views.get_openai_service') as openai_mock:
            openai_mock.return_value.generate_clinical_analysis.return_value = {'risk_level': 'high'}
            request = APIRequestFactory().post('/api/v1/clin-gpt/analyze/', payload, format='json')
            response = views.analyze_patient(request)
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_never_broadcasts(self):
        with patch.object(ns, 'send_critical_alert') as broadcast:
            self.post(token='token')
            self.post()
        broadcast.assert_not_called()
        self.mocks['messaging'].send_each_for_multicast.assert_not_called()
        self.mocks['messaging'].send_multicast.assert_not_called()

    def test_sends_only_to_request_token(self):
        data = self.post(token='token')
        self.assertEqual(data['notification_status'], 'sent')
        self.assertIsNone(data['notification_error'])
        self.assertEqual(self.mocks['messaging'].send.call_count, 1)
        self.assertEqual(self.mocks['messaging'].Message.call_args.kwargs['token'], 'token')

    def test_skipped_without_token(self):
        data = self.post()
        self.assertEqual(data['notification_status'], 'skipped')
        self.mocks['messaging'].send.assert_not_called()


class WebhookSecretTests(FirebaseMockMixin, SimpleTestCase):
    def post(self, secret=None):
        extra = {} if secret is None else {'HTTP_X_WEBHOOK_SECRET': secret}
        with patch('apps.clin_gpt.services.rule_engine_service.RuleEngineService.evaluate',
                   return_value={'highest_severity': 'critical', 'alert_count': 1}), \
                patch('apps.clin_gpt.services.alert_advice_service.generate_alert_advice',
                      return_value={'text': 'Seek care now.', 'source': 'fallback'}):
            request = APIRequestFactory().post(
                '/api/v1/clin-gpt/sensor-webhook/',
                {'device_id': '9090', 'fcm_token': 'token', 'heart_rate': 155, 'spo2': 97,
                 'temperature_f': 98.6, 'systolic_bp': 140, 'diastolic_bp': 90},
                format='json', **extra)
            return views.sensor_webhook(request)

    @override_settings(WEBHOOK_SHARED_SECRET='test-secret')
    def test_missing_header_rejected(self):
        response = self.post()
        self.assertEqual(response.status_code, 401)
        self.mocks['messaging'].send.assert_not_called()

    @override_settings(WEBHOOK_SHARED_SECRET='test-secret')
    def test_wrong_header_rejected_with_same_message(self):
        missing = self.post()
        wrong = self.post(secret='not-the-secret')
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.data, missing.data)
        self.assertNotIn('test-secret', str(wrong.data))
        self.mocks['messaging'].send.assert_not_called()

    @override_settings(WEBHOOK_SHARED_SECRET='test-secret')
    def test_correct_header_accepted(self):
        response = self.post(secret='test-secret')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['notification_status'], 'sent')

    @override_settings(WEBHOOK_SHARED_SECRET='')
    def test_empty_setting_rejects_everything(self):
        for secret in (None, '', 'test-secret'):
            self.assertEqual(self.post(secret=secret).status_code, 401)
        self.mocks['messaging'].send.assert_not_called()
