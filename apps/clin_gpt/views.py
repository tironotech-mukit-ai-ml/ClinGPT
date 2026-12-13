"""
CLIN_GPT Views - API endpoints for clinical analysis
"""
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from .services.openai_service import get_openai_service
from datetime import datetime
from django.core.cache import cache
import functools
import hmac
import logging
import traceback
import openai

logger = logging.getLogger(__name__)




def require_webhook_secret(view_func):
    """
    Require the X-Webhook-Secret header to match settings.WEBHOOK_SHARED_SECRET.

    Fails closed: if the setting is empty or unset, every request is rejected.
    A missing or wrong header gets the same generic 401. The header value and
    the secret are never logged.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from django.conf import settings

        expected = (getattr(settings, 'WEBHOOK_SHARED_SECRET', '') or '').encode('utf-8')
        provided = (request.headers.get('X-Webhook-Secret') or '').encode('utf-8')
        if not expected or not hmac.compare_digest(provided, expected):
            return Response({
                'success': False,
                'message': 'Unauthorized'
            }, status=status.HTTP_401_UNAUTHORIZED)
        return view_func(request, *args, **kwargs)
    return wrapper


@api_view(['POST'])
@require_webhook_secret
def sensor_webhook(request):
    """
    Webhook called whenever a new sensor reading arrives from the Rex API.

    Endpoint: POST /api/v1/clin-gpt/sensor-webhook/
    Header:   X-Webhook-Secret: <shared secret>  (401 if missing or wrong)

    Request Body (device_id is required; every vital is optional, so a
    partial reading such as only heart_rate is accepted):
    {
        "device_id": "9090",
        "fcm_token": "<device push token>",
        "patient_id": 123,
        "heart_rate": 155,
        "spo2": 97,
        "respiratory_rate": 18,
        "temperature_f": 98.6,
        "systolic_bp": 140,
        "diastolic_bp": 90
    }

    Vitals that are missing, null or "" are ignored. A wrong type
    (e.g. "abc") returns 400. An out-of-range value is dropped and listed
    in "ignored_fields", and the other vitals are still evaluated. A request
    with no heart_rate, spo2, respiratory_rate or blood pressure returns
    400 "No vitals provided". temperature_f is accepted but does not
    trigger alerts.
    """
    from .services.sensor_service import normalize_sensor_payload, validate_vitals
    from .services.rule_engine_service import RuleEngineService

    device_id = request.data.get('device_id')
    if not device_id:
        return Response({
            'success': False,
            'message': 'device_id is required'
        }, status=status.HTTP_400_BAD_REQUEST)

    # The mobile team sends the token with the vitals, so no database lookup
    fcm_token = request.data.get('fcm_token')
    patient_id = request.data.get('patient_id')

    # Normalize raw sensor fields (missing / null / "" vitals are left out),
    # then validate each vital on its own.
    clean, ignored, invalid = validate_vitals(
        normalize_sensor_payload(request.data)
    )

    # Wrong type (e.g. "abc"): reject the request and name the field
    if invalid:
        return Response({
            'success': False,
            'message': 'Invalid vital value',
            'errors': invalid,
            'ignored_fields': ignored
        }, status=status.HTTP_400_BAD_REQUEST)

    # Out-of-range values (sensor glitches) are dropped, not fatal
    if ignored:
        logger.warning(f"[Webhook] device_id={device_id} ignored out-of-range fields: {ignored}")

    # Nothing we monitor is left (temperature alone does not count)
    monitored = (
        'heart_rate', 'spo2', 'respiration_rate',
        'blood_pressure_systolic', 'blood_pressure_diastolic',
    )
    if not any(name in clean for name in monitored):
        return Response({
            'success': False,
            'message': 'No vitals provided',
            'ignored_fields': ignored
        }, status=status.HTTP_400_BAD_REQUEST)

    patient_data = clean

    # STEP: Rule Engine check (deterministic thresholds) — runs BEFORE the LLM
    rule_engine_input = {
        'hr_bpm': patient_data.get('heart_rate'),
        'oxygen_spo2_pct': patient_data.get('spo2'),
        'respiratory_rate_bpm': patient_data.get('respiration_rate'),
        'blood_pressure': {
            'sbp_mmhg': patient_data.get('blood_pressure_systolic'),
            'dbp_mmhg': patient_data.get('blood_pressure_diastolic'),
        },
    }
    rule_result = RuleEngineService.evaluate(rule_engine_input)
    highest_severity = rule_result.get('highest_severity', 'none')

    logger.info(f"[Webhook] device_id={device_id} highest_severity={highest_severity} alerts={rule_result.get('alert_count')}")

    notif_result = None
    suggestion = None
    notification_status = 'not_required'
    notification_error = None
    if highest_severity != 'none':
        from .services.notification_service import send_alert_to_token
        from .services.alert_advice_service import generate_alert_advice

        # One-line "what to do now" — LLM with a fixed fallback; never raises
        suggestion = generate_alert_advice(rule_result, patient_data)
        logger.info(f"[Webhook] Alert suggestion ({suggestion['source']}): {suggestion['text']}")

        try:
            notif_result = send_alert_to_token(
                fcm_token=fcm_token,
                summary=suggestion['text'],
                risk_level=highest_severity,
                patient_ref=f"patient_id={patient_id}" if patient_id else None
            )
            logger.info(f"[Webhook] Notification result: {notif_result}")
        except Exception as e:
            logger.error(f"[Webhook] Failed to send notification: {str(e)}")
            notification_error = type(e).__name__

        if notif_result and notif_result.get('sent'):
            notification_status = 'sent'
        elif notif_result and notif_result.get('skipped'):
            notification_status = 'skipped'
        else:
            notification_status = 'failed'
            if notif_result:
                notification_error = notif_result.get('error')
            logger.error(f"[Webhook] Notification failed for device_id={device_id}: {notification_error}")

    return Response({
        'success': True,
        'device_id': device_id,
        'patient_id': patient_id,
        'highest_severity': highest_severity,
        'suggestion': suggestion['text'] if suggestion else None,
        'notification': notif_result,
        'notification_status': notification_status,
        'notification_error': notification_error,
        'ignored_fields': ignored,
        'timestamp': datetime.now().isoformat()
    }, status=status.HTTP_200_OK)





@api_view(['GET'])
def analyze_patient_by_id(request, patient_id):
    """
    Generate the full LLM vitals report for one patient, looked up by ID.
    Called by the Laravel EMR (EmrController::aiInsight).

    Endpoint: GET /api/v1/clin-gpt/analyze-patient/<patient_id>/

    Looks up the patient (by external_patient_ref = the Laravel patient id) and
    their most recent VitalReading in the Django database, then runs:
    Validation -> Rule Engine -> Normalization -> FAISS -> XGBoost
    -> Report Context -> LLM report.
    """
    from .models import Patient, VitalReading
    from .services.validation_service import ValidationService
    from .services.rule_engine_service import RuleEngineService
    from .services.feature_normalization_service import FeatureNormalizationService
    from .services.faiss_retrieval_service import FAISSRetrievalService
    from .services.ml_risk_prediction_service import MLRiskPredictionService
    from .services.report_context_service import ReportContextService

    try:
        # 1. Find the patient and their latest reading
        patient = Patient.objects.filter(external_patient_ref=str(patient_id)).first()
        if not patient:
            return Response({
                'success': False,
                'message': f'No patient found for patient_id={patient_id}'
            }, status=status.HTTP_404_NOT_FOUND)

        reading = (VitalReading.objects
                   .filter(patient=patient)
                   .order_by('-recorded_at')
                   .first())
        if not reading:
            return Response({
                'success': False,
                'message': f'No vitals recorded yet for patient_id={patient_id}'
            }, status=status.HTTP_404_NOT_FOUND)

        # 2. Serve a cached report if this patient's latest reading is unchanged
        cache_key = f'patient_report:{patient.pk}:{reading.pk}'
        cached_response = cache.get(cache_key)
        if cached_response:
            cached_response['data']['cached'] = True
            return Response(cached_response, status=status.HTTP_200_OK)

        # 3. Validation
        raw_payload = {
            'hr_bpm': reading.hr_bpm,
            'oxygen_spo2_pct': reading.oxygen_spo2_pct,
            'respiratory_rate_bpm': reading.respiratory_rate_bpm,
            'sbp_mmhg': reading.sbp_mmhg,
            'dbp_mmhg': reading.dbp_mmhg,
            'glucose_mgdl': reading.glucose_mgdl,
            'cholesterol_mgdl': reading.cholesterol_mgdl,
            'hemoglobin_gdl': reading.hemoglobin_gdl,
            'temperature_f': reading.temperature_f,
            'weight_kg': reading.weight_kg,
            'step_count': reading.step_count,
            'ecg': int(bool(reading.ecg)),
            'stethoscope': int(bool(reading.stethoscope)),
            'fall_detected': int(bool(reading.fall_detected)),
            'demographics': {
                'age_group': patient.age_group,
                'biological_sex': patient.biological_sex,
            },
        }
        validation = ValidationService.validate(raw_payload)
        if not validation['valid']:
            return Response({
                'success': False,
                'message': 'Latest vitals for this patient failed validation',
                'errors': validation['errors']
            }, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        clean = validation['data']
        demographics = clean.get('demographics', {})

        # 4. Rule Engine
        rule_result = RuleEngineService.evaluate(clean)

        # 5. Normalization -> FAISS -> ML (ML/FAISS failures must not block the report)
        ml_result = {}
        faiss_neighbors = []
        try:
            norm_input = dict(clean)
            norm_input['demographics'] = demographics
            norm = FeatureNormalizationService.normalize(norm_input)
            neighbors = FAISSRetrievalService.search(norm['vector'], k=5)
            faiss_neighbors = [(n.get('faiss_row'), n.get('distance')) for n in neighbors]
            ml_result = MLRiskPredictionService.predict(norm['vector'], neighbors) or {}
        except Exception as e:
            logger.error(f"[analyze-patient] ML/FAISS step failed: {str(e)}")

        # 6. Report context -> LLM report
        context = ReportContextService.build_context(
            current_case_raw=clean,
            demographics=demographics,
            rule_engine_result=rule_result,
            ml_prediction=ml_result,
            faiss_neighbors=faiss_neighbors,
            metadata_lookup=FAISSRetrievalService._metadata or [],
        )
        report = get_openai_service().generate_vitals_report(context)

        if report.get('error'):
            logger.error(f"[analyze-patient] LLM report failed: {report.get('error')}")
            return Response({
                'success': False,
                'message': 'AI service error. Please try again.',
                'error': 'External API error'
            }, status=status.HTTP_502_BAD_GATEWAY)

        report['patient_id'] = patient_id
        report['reading_recorded_at'] = reading.recorded_at.isoformat()
        report['highest_severity'] = rule_result.get('highest_severity', 'none')
        report['rule_engine_alerts'] = context.get('alerts', [])
        report['ml_prediction'] = context.get('ml_prediction')
        report['disclaimer'] = (
            "This is an AI-generated recommendation for clinical decision support purposes only. "
            "It must be reviewed and approved by a licensed healthcare professional before "
            "any clinical action is taken. This system is not intended to replace clinical judgment."
        )

        response_body = {
            'success': True,
            'data': report,
            'timestamp': datetime.now().isoformat()
        }
        cache.set(cache_key, response_body, 3600)
        return Response(response_body, status=status.HTTP_200_OK)

    except openai.APITimeoutError as e:
        logger.error(f"OpenAI API timeout: {str(e)}")
        return Response({
            'success': False,
            'message': 'Request timed out. Please try again.',
            'error': 'API timeout'
        }, status=status.HTTP_504_GATEWAY_TIMEOUT)

    except Exception as e:
        logger.error(f"Unexpected error in analyze-patient: {str(e)}")
        logger.error(traceback.format_exc())
        return Response({
            'success': False,
            'message': 'An unexpected error occurred. Please try again.',
            'error': 'Internal server error'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
