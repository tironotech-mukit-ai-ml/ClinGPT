"""
Sensor Service - Normalizes sensor readings into the pipeline's expected vitals format.
"""


def normalize_sensor_payload(payload: dict) -> dict:
    """
    Maps raw sensor fields from the webhook request into the
    field names your rule engine / OpenAI pipeline expect.
    """
    return {
        'heart_rate': payload.get('heart_rate'),
        'spo2': payload.get('spo2'),
        'temperature': payload.get('temperature_f'),
        'blood_pressure_systolic': payload.get('systolic_bp'),
        'blood_pressure_diastolic': payload.get('diastolic_bp'),
    }