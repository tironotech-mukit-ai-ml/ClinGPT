"""
Sensor Service - Normalizes sensor readings into the pipeline's expected vitals format.
"""


# Request field name -> internal field name used by the serializer / rule engine.
SENSOR_FIELD_MAP = (
    ('heart_rate', 'heart_rate'),
    ('spo2', 'spo2'),
    ('respiratory_rate', 'respiration_rate'),
    ('temperature_f', 'temperature'),
    ('systolic_bp', 'blood_pressure_systolic'),
    ('diastolic_bp', 'blood_pressure_diastolic'),
)


def _is_missing(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def normalize_sensor_payload(payload: dict) -> dict:
    """
    Maps raw sensor fields from the webhook request into the
    field names the rule engine / OpenAI pipeline expect.

    Vitals that are missing, None or an empty string are left out, so a
    partial reading (for example only heart_rate) never sends null values
    to the serializer. Values are not range-checked here.
    """
    normalized = {}
    for source_key, target_key in SENSOR_FIELD_MAP:
        value = payload.get(source_key)
        if _is_missing(value):
            continue
        normalized[target_key] = value.strip() if isinstance(value, str) else value
    return normalized



# Error codes that mean "a number, but outside the allowed range".
_RANGE_ERROR_CODES = {'min_value', 'max_value'}


def validate_vitals(normalized: dict):
    """
    Validates each vital on its own, using the ranges defined on
    PatientVitalsSerializer.

    Returns (clean, ignored, invalid):
      clean   - internal field name -> validated value (safe to evaluate)
      ignored - request field name -> reason; out-of-range values (sensor
                glitches) that are dropped while the other vitals are kept
      invalid - request field name -> message; wrong type, e.g. "abc".
                The view should answer 400 when this is not empty.
    """
    # Imported here to avoid a circular import at module load time.
    from rest_framework.exceptions import ValidationError as DRFValidationError
    from apps.clin_gpt.serializers import PatientVitalsSerializer

    fields = PatientVitalsSerializer().fields
    request_name = {target: source for source, target in SENSOR_FIELD_MAP}

    clean, ignored, invalid = {}, {}, {}

    for name, value in normalized.items():
        try:
            clean[name] = fields[name].run_validation(value)
        except DRFValidationError as exc:
            codes = set(exc.get_codes())
            message = str(exc.detail[0])
            if codes and codes <= _RANGE_ERROR_CODES:
                ignored[request_name[name]] = message
            else:
                invalid[request_name[name]] = message

    # A systolic value that is not above diastolic is a glitch: drop both.
    systolic = clean.get('blood_pressure_systolic')
    diastolic = clean.get('blood_pressure_diastolic')
    if systolic is not None and diastolic is not None and systolic <= diastolic:
        del clean['blood_pressure_systolic']
        del clean['blood_pressure_diastolic']
        reason = 'Systolic pressure must be greater than diastolic pressure'
        ignored['systolic_bp'] = reason
        ignored['diastolic_bp'] = reason

    return clean, ignored, invalid