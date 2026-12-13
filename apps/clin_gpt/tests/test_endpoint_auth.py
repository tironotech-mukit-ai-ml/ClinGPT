"""Tests for the shared secret on analyze-patient. No database or network calls."""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from apps.clin_gpt import views
from apps.clin_gpt.models import Patient


@override_settings(WEBHOOK_SHARED_SECRET='test-secret')
class AnalyzePatientAuthTests(SimpleTestCase):
    def setUp(self):
        patcher = patch.object(Patient, 'objects')
        self.patients = patcher.start()
        self.addCleanup(patcher.stop)
        self.patients.filter.return_value.first.return_value = None

        patcher = patch.object(views, 'get_openai_service')
        self.openai = patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, secret=None):
        extra = {} if secret is None else {'HTTP_X_WEBHOOK_SECRET': secret}
        request = APIRequestFactory().get('/api/v1/clin-gpt/analyze-patient/1/', **extra)
        return views.analyze_patient_by_id(request, patient_id=1)

    def assert_unauthorized(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data, {'success': False, 'message': 'Unauthorized'})
        self.patients.filter.assert_not_called()
        self.openai.assert_not_called()

    def test_no_header(self):
        self.assert_unauthorized(self.get())

    def test_wrong_header(self):
        self.assert_unauthorized(self.get('wrong'))

    @override_settings(WEBHOOK_SHARED_SECRET='')
    def test_unset_secret_rejects_everyone(self):
        self.assert_unauthorized(self.get('test-secret'))

    def test_correct_header(self):
        response = self.get('test-secret')
        self.assertEqual(response.status_code, 404)
        self.patients.filter.assert_called_once_with(external_patient_ref='1')
        self.openai.assert_not_called()
    def test_ci_gate_proof_deliberate_failure(self):
        self.assertEqual(1, 2, 'deliberate failure to prove CI blocks bad changes')
