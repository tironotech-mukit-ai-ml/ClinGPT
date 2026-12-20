from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clin_gpt', '0007_delete_devicetoken'),
    ]

    operations = [
        migrations.CreateModel(
            name='DeviceWatchStatus',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('device_id', models.CharField(max_length=100, unique=True)),
                ('patient_id', models.CharField(blank=True, default='', max_length=100)),
                ('fcm_token', models.CharField(blank=True, default='', help_text='Latest token sent by the mobile app. Cleared when FCM reports it stale.', max_length=1024)),
                ('last_pulse_at', models.DateTimeField(db_index=True, help_text='Server time when the last valid heart_rate was received.')),
                ('last_wear_alert_at', models.DateTimeField(blank=True, help_text="When 'Please wear the watch' was last sent. One alert per gap: no new alert until a newer pulse arrives.", null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Device Watch Status',
                'verbose_name_plural': 'Device Watch Statuses',
                'db_table': 'device_watch_status',
            },
        ),
    ]
