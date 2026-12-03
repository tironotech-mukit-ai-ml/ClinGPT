"""
CLIN_GPT app configuration
"""
from django.apps import AppConfig


class ClinGptConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.clin_gpt"
    verbose_name = "ClinGPT"
