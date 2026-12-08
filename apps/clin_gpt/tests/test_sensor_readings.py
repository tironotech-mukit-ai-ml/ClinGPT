"""Tests for partial sensor readings. Firebase is mocked; the rule engine is real."""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from apps.clin_gpt import views
from apps.clin_gpt.tests.test_notifications import FirebaseMockMixin


@override_settings(WEBHOOK_SHARED_SECRET='test-secret')
class PartialSensorReadingTests(FirebaseMockMixin, SimpleTestCase):
    def post(self, vitals):
        payload = {'device_id': '9090', 'fcm_token': 'token'}
        payload.update(vitals)
        with patch('apps.clin_gpt.services.alert_advice_service.generate_alert_advice',
                   return_value={'text': 'Seek care now.', 'source': 'fallback'}):
            request = APIRequestFactory().post(
                '/api/v1/clin-gpt/sensor-webhook/', payload,
                format='json', HTTP_X_WEBHOOK_SECRET='test-secret')
            return views.sensor_webhook(request)

    def assert_alert_sent(self, vitals):
        response = self.post(vitals)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['highest_severity'], 'critical')
        self.assertEqual(response.data['notification_status'], 'sent')
        self.assertEqual(self.mocks['messaging'].Message.call_args.kwargs['token'], 'token')
        return response.data

    # --- one vital at a time, critical value -> alert -----------------
    def test_only_heart_rate_critical(self):
        self.assert_alert_sent({'heart_rate': 155})

    def test_only_spo2_critical(self):
        self.assert_alert_sent({'spo2': 85})

    def test_only_blood_pressure_critical(self):
        self.assert_alert_sent({'systolic_bp': 185, 'diastolic_bp': 125})

    def test_only_systolic_critical(self):
        self.assert_alert_sent({'systolic_bp': 185})

    def test_only_respiratory_rate_critical(self):
        self.assert_alert_sent({'respiratory_rate': 35})

    # --- missing, null and empty values --------------------------------
    def test_null_and_empty_values_ignored(self):
        data = self.assert_alert_sent({
            'heart_rate': 155, 'spo2': None, 'respiratory_rate': '',
            'systolic_bp': None, 'diastolic_bp': ' '})
        self.assertEqual(data['ignored_fields'], {})

    # --- invalid and out-of-range values --------------------------------
    def test_invalid_type_returns_400(self):
        response = self.post({'heart_rate': 'abc'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('heart_rate', response.data['errors'])
        self.mocks['messaging'].send.assert_not_called()

    def test_out_of_range_field_ignored_others_evaluated(self):
        data = self.assert_alert_sent({'heart_rate': 155, 'spo2': 150})
        self.assertIn('spo2', data['ignored_fields'])

    def test_systolic_not_above_diastolic_dropped(self):
        data = self.assert_alert_sent({
            'heart_rate': 155, 'systolic_bp': 100, 'diastolic_bp': 120})
        self.assertIn('systolic_bp', data['ignored_fields'])
        self.assertIn('diastolic_bp', data['ignored_fields'])

    # --- no usable vitals -----------------------------------------------
    def test_no_vitals_returns_400(self):
        response = self.post({})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['message'], 'No vitals provided')
        self.mocks['messaging'].send.assert_not_called()

    def test_temperature_only_returns_400(self):
        response = self.post({'temperature_f': 104.0})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['message'], 'No vitals provided')

    def test_only_out_of_range_returns_400(self):
        response = self.post({'spo2': 150})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['message'], 'No vitals provided')
        self.assertIn('spo2', response.data['ignored_fields'])

    # --- normal value -> no alert ---------------------------------------
    def test_normal_single_vital_not_required(self):
        response = self.post({'heart_rate': 72})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['highest_severity'], 'none')
        self.assertEqual(response.data['notification_status'], 'not_required')
        self.mocks['messaging'].send.assert_not_called()
