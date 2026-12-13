"""
CLIN_GPT URLs
"""
from django.urls import path
from . import views

urlpatterns = [
    path('clin-gpt/analyze/', views.analyze_patient, name='analyze_patient'),
    path('clin-gpt/analyze-patient/<int:patient_id>/', views.analyze_patient_by_id, name='analyze_patient_by_id'),
    path('clin-gpt/emr-analysis/', views.analyze_emr, name='analyze_emr'),
    path('clin-gpt/register-device/', views.register_device_token, name='register_device_token'),
    path('clin-gpt/sensor-webhook/', views.sensor_webhook, name='sensor_webhook'),
    path('clin-gpt/analyze-demo/', views.analyze_demo, name='analyze_demo'),
]