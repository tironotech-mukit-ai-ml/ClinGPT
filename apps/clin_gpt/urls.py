"""
CLIN_GPT URLs
"""
from django.urls import path
from . import views

urlpatterns = [
    path('clin-gpt/analyze-patient/<int:patient_id>/', views.analyze_patient_by_id, name='analyze_patient_by_id'),
    path('clin-gpt/sensor-webhook/', views.sensor_webhook, name='sensor_webhook'),
]