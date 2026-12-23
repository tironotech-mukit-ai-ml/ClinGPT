from django.db import migrations


class Migration(migrations.Migration):
    """Removes ClinicalGuideline from Django only. The clinical_guidelines
    table is deliberately left in the database, so no data is dropped and
    the previous release can still be rolled back to."""

    dependencies = [
        ('clin_gpt', '0008_devicewatchstatus'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel(name='ClinicalGuideline')],
            database_operations=[],
        ),
    ]
