"""
OpenAI Service - generates the vitals report used by analyze-patient,
with PHI detection/redaction. The report does not use RAG retrieval.
"""
import openai
from django.conf import settings
from django.core.cache import cache
import hashlib
import json
import logging
import threading

# Import Guardrails and RAG services
from .phi_guardrail import get_phi_guardrail
from apps.clin_gpt.services.report_context_service import ReportContextService
from .rag_service import get_rag_service
from apps.clin_gpt.services.validation_service import ValidationService
from apps.clin_gpt.services.feature_normalization_service import FeatureNormalizationService
from apps.clin_gpt.services.faiss_retrieval_service import FAISSRetrievalService
logger = logging.getLogger(__name__)

# Module-level singleton instance and lock
_openai_service_instance = None
_openai_service_lock = threading.Lock()


class OpenAIService:
    """
    Service that generates the vitals report with the OpenAI model,
    applying PHI guardrails to the input and the output.
    """

    def __init__(self):
        openai.api_key = settings.OPENAI_API_KEY
        self.model = settings.OPENAI_MODEL
        self.timeout = getattr(settings, 'OPENAI_TIMEOUT', 30)  # 30 second timeout

        # Initialize Guardrails and RAG (both use singleton pattern)
        self.guardrail = get_phi_guardrail()
        self.rag = get_rag_service()

        logger.info(
            f"OpenAI Service initialized with Guardrails={self.guardrail.enabled}, "
            f"RAG={self.rag.enabled}, Timeout={self.timeout}s"
        )

    def generate_vitals_report(self, report_context: dict) -> dict:
        """
        Generate a clinical report from wearable vitals pipeline output.

        Parameters
        ----------
        report_context : dict
            Output of ReportContextService.build_context() — contains
            current_reading (raw vitals), alerts (Rule Engine), highest_severity,
            ml_prediction (risk_score/risk_label/class_probabilities), and
            similar_cases (FAISS neighbors with raw vitals + risk_label).

        Returns
        -------
        dict - the report fields plus model, cached, usage, rag_enabled (False),
        sources (empty) and guardrails. On failure, it has an 'error' key.
        """
        # STEP 1: Input guardrails (defensive — this pipeline's data is
        # structured vitals/demographics, not free-text PHI, but we run
        # this for HIPAA-audit consistency with the rest of the system).
        # NOTE: apply_input_guardrails was designed for the flat symptom
        # schema; if it errors on this nested structure, we log and
        # proceed with the original context rather than blocking a
        # potentially urgent clinical report.
        input_phi_detections = []
        safe_context = report_context
        try:
            safe_context, input_phi_detections = self.guardrail.apply_input_guardrails(
                report_context
            )
            if input_phi_detections:
                logger.warning(
                    f"Input Guardrails detected {len(input_phi_detections)} "
                    f"entities in vitals report context"
                )
                self._log_phi_detections(input_phi_detections, 'input')
        except Exception as e:
            logger.warning(
                f"Guardrail input scan failed on vitals context, proceeding "
                f"unredacted (structured vitals data, low PHI risk): {e}"
            )

        # STEP 2: No RAG — this schema has no symptoms/history free text.
        prompt = self._build_vitals_report_prompt(safe_context)

        try:
            # STEP 3: Call OpenAI API
            system_prompt = (
                "You are an expert medical AI assistant providing clinical decision "
                "support for continuous wearable vital-sign monitoring. "
                "You are given: the patient's current vitals, alerts already fired by "
                "a deterministic Rule Engine (fixed clinical thresholds), a probabilistic "
                "risk prediction from a machine learning model trained on historical cases, "
                "and the most similar historical cases with their outcomes. "
                "Synthesize ALL of this into a clear clinical summary. "
                "The Rule Engine and ML model may occasionally disagree — if so, note it "
                "explicitly and lean toward the more cautious interpretation. "
                "Always include: summary, concerns, recommendations, and risk level. "
                "Be precise, evidence-based, and cautious. "
                "IMPORTANT: This is decision support only. A physician must review all recommendations."
            )

            response = openai.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt}
                ],
                max_completion_tokens=4000,
                reasoning_effort="low",
                response_format={"type": "json_object"},
                timeout=self.timeout
            )

            result = json.loads(response.choices[0].message.content)

            # STEP 4: Output guardrails (scan for PHI leaks in the generated text)
            safe_result, output_phi_detections = self.guardrail.apply_output_guardrails(result)

            if output_phi_detections:
                logger.error(
                    f"⚠️ OUTPUT GUARDRAIL ALERT: Detected {len(output_phi_detections)} "
                    f"PHI leaks in vitals report AI response!"
                )
                self._log_phi_detections(output_phi_detections, 'output')

            # STEP 5: Metadata
            safe_result['model'] = self.model
            safe_result['cached'] = False
            safe_result['usage'] = {
                'prompt_tokens': response.usage.prompt_tokens,
                'completion_tokens': response.usage.completion_tokens,
                'total_tokens': response.usage.total_tokens
            }
            safe_result['rag_enabled'] = False
            safe_result['sources'] = []
            safe_result['guardrails'] = {
                'enabled': self.guardrail.enabled,
                'input_phi_detected': len(input_phi_detections),
                'output_phi_detected': len(output_phi_detections),
                'phi_types_detected': list(set(
                    d['type'] for d in input_phi_detections + output_phi_detections
                ))
            }

            return safe_result

        except Exception as e:
            logger.error(f"OpenAI API Error (vitals report): {str(e)}")
            import traceback
            traceback.print_exc()

            return {
                'error': str(e),
                'summary': 'Unable to generate AI analysis at this time.',
                'concerns': [],
                'recommendations': ['Please consult with a physician for manual assessment.'],
                'risk_level': 'unknown',
                'confidence': 'low',
                'guardrails': {'enabled': self.guardrail.enabled},
                'rag_enabled': False,
                'sources': [],
            }

    def _build_vitals_report_prompt(self, context: dict) -> str:
        """
        Build the LLM prompt from ReportContextService's assembled context.
        Reuses ReportContextService.to_prompt_text() as the single source
        of truth for how raw values are formatted, then wraps it with the
        JSON output instructions.
        """
        from apps.clin_gpt.services.report_context_service import ReportContextService

        base_text = ReportContextService.to_prompt_text(context)

        instructions = (
            "\n\nProvide your analysis in the following JSON format:\n"
            "{\n"
            '  "summary": "Brief overview of patient status, referencing both the '
            'Rule Engine alerts and the ML risk prediction",\n'
            '  "concerns": ["List of clinical concerns based on abnormal values and '
            'similar historical cases"],\n'
            '  "recommendations": ["Specific actionable recommendations"],\n'
            '  "risk_level": "low|moderate|high|critical",\n'
            '  "confidence": "low|medium|high"\n'
            "}"
        )

        return base_text + instructions

    def _log_phi_detections(self, detections: list, detection_type: str):
        """
        Log PHI detections to database for audit trail

        Args:
            detections: List of detected PHI entities
            detection_type: 'input' or 'output'
        """
        # Skip logging if database is not set up (SQLite or migrations not run)
        if not settings.GUARDRAILS_LOG_PHI_DETECTIONS:
            return

        try:
            from apps.clin_gpt.models import PHIDetectionLog
            from django.db import connection

            # Check if table exists before trying to log
            table_names = connection.introspection.table_names()
            if 'phi_detection_logs' not in table_names:
                logger.debug("PHI detection logs table not created yet. Run migrations to enable logging.")
                return

            for detection in detections:
                PHIDetectionLog.objects.create(
                    entity_type=detection['type'],
                    field_name=detection.get('field', 'unknown'),
                    is_output_leak=(detection_type == 'output'),
                    confidence_score=detection.get('confidence', 0),
                    text_length=detection.get('end', 0) - detection.get('start', 0),
                    position_start=detection.get('start', 0),
                    position_end=detection.get('end', 0)
                )

        except Exception as e:
            logger.debug(f"PHI detection logging skipped: {str(e)}")


# Module-level singleton factory function
def get_openai_service() -> OpenAIService:
    """
    Get or create the singleton OpenAI service instance.
    Thread-safe singleton pattern to avoid re-initializing services.

    Returns:
        OpenAIService: Singleton instance of the OpenAI service
    """
    global _openai_service_instance

    if _openai_service_instance is None:
        with _openai_service_lock:
            # Double-check locking pattern
            if _openai_service_instance is None:
                logger.info("Creating OpenAI service singleton instance")
                _openai_service_instance = OpenAIService()

    return _openai_service_instance
