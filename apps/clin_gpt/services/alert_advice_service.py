"""
alert_advice_service.py
───────────────────────
ClinGPT — one-line "what should the patient do now?" suggestion for alerts.

Called AFTER the Rule Engine has already decided an alert exists. The LLM never
decides whether to alert — it only words a short instruction for the push
notification. If the LLM is slow, down, or returns something unusable, a fixed
fallback sentence is used, so an alert is never delayed or lost because of it.

DRAFT — pending physician approval: the system prompt below and the
FALLBACK_ADVICE sentences are clinical content and must be reviewed and
approved by the physician before production use.

Usage:
    from apps.clin_gpt.services.alert_advice_service import generate_alert_advice

    advice = generate_alert_advice(rule_result, patient_data)
    advice["text"]    # one line, safe to put in a push notification
    advice["source"]  # "llm" | "cache" | "fallback"

generate_alert_advice() never raises.

Optional settings:
    ALERT_ADVICE_MODEL  — model for this call (default: settings.OPENAI_MODEL)
"""

import hashlib
import logging
import re

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

ADVICE_TIMEOUT_SECONDS = 4      # hard cap so the push is never held up for long
ADVICE_CACHE_SECONDS = 300      # reuse advice for the same alert pattern
MAX_ADVICE_CHARS = 140          # push body is cut at 150 by notification_service

# Used whenever the LLM call fails or returns unusable text.
# DRAFT — pending physician approval.
FALLBACK_ADVICE = {
    "critical": (
        "Critical reading detected. Stop what you are doing, sit down, and "
        "call your doctor or emergency services now."
    ),
    "warning": (
        "A reading is outside the safe range. Rest, recheck in a few minutes, "
        "and contact your doctor if it stays abnormal."
    ),
}

# Only these numeric vitals are ever sent to the LLM — no free text, no IDs.
_VITAL_LABELS = {
    "heart_rate": "heart rate (bpm)",
    "spo2": "SpO2 (%)",
    "respiration_rate": "respiratory rate (breaths/min)",
    "blood_pressure_systolic": "systolic BP (mmHg)",
    "blood_pressure_diastolic": "diastolic BP (mmHg)",
    "temperature": "temperature (°F)",
    "glucose": "glucose (mg/dL)",
}

# DRAFT — pending physician approval.
_SYSTEM_PROMPT = (
    "You write a one-line safety instruction for a patient whose wearable just "
    "triggered a vital-sign alert. Rules:\n"
    "- Output exactly ONE sentence of plain text, at most 25 words, addressed "
    "to the patient ('you'). Say what to do right now.\n"
    "- Critical alert: tell the patient to stop activity and contact their "
    "doctor or emergency services immediately.\n"
    "- Warning alert: tell the patient to rest and recheck shortly, and when "
    "to contact their doctor.\n"
    "- Tailor the action to the vitals that triggered the alert.\n"
    "- Do not diagnose. Do not name medications or doses. Do not repeat the "
    "numbers. Do not mention AI, the system, or rules."
)

_client = None


def _get_client():
    """Lazily build a dedicated short-timeout client (no retries)."""
    global _client
    if _client is None:
        import openai
        _client = openai.OpenAI(
            api_key=settings.OPENAI_API_KEY,
            timeout=ADVICE_TIMEOUT_SECONDS,
            max_retries=0,
        )
    return _client


def _fallback(severity: str) -> dict:
    text = FALLBACK_ADVICE.get(severity, FALLBACK_ADVICE["warning"])
    return {"text": text, "source": "fallback"}


def _cache_key(alerts: list) -> str:
    """Key on (parameter, severity, direction) — values are not repeated in the
    advice, so the same pattern can safely reuse the same sentence."""
    parts = sorted(
        (
            str(a.get("parameter")),
            str(a.get("severity")),
            "low" if "low" in str(a.get("message", "")).lower() else "high",
        )
        for a in alerts
    )
    digest = hashlib.sha256(repr(parts).encode()).hexdigest()[:32]
    return f"alert_advice:{digest}"


def _build_user_prompt(alerts: list, vitals: dict) -> str:
    lines = ["Alerts:"]
    for a in alerts:
        lines.append(f"- [{a.get('severity')}] {a.get('message')}")
    lines.append("")
    lines.append("Current vitals:")
    for key, label in _VITAL_LABELS.items():
        value = (vitals or {}).get(key)
        if value is not None:
            lines.append(f"- {label}: {value}")
    return "\n".join(lines)


def _clean(text: str):
    """Reduce model output to one short line, or None if unusable."""
    if not text:
        return None
    line = text.strip().splitlines()[0].strip().strip('"\'`').strip()
    line = re.sub(r"\s+", " ", line)
    if len(line) < 10:
        return None
    if len(line) > MAX_ADVICE_CHARS:
        line = line[:MAX_ADVICE_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return line


def generate_alert_advice(rule_result: dict, vitals: dict) -> dict:
    """
    Return {"text": <one line>, "source": "llm" | "cache" | "fallback"}.
    Never raises; always returns usable text.
    """
    alerts = (rule_result or {}).get("alerts") or []
    severity = (rule_result or {}).get("highest_severity", "warning")

    if not alerts:
        return _fallback(severity)

    try:
        key = _cache_key(alerts)
        cached = cache.get(key)
        if cached:
            return {"text": cached, "source": "cache"}

        response = _get_client().chat.completions.create(
            model=getattr(settings, "ALERT_ADVICE_MODEL", None) or settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": _build_user_prompt(alerts, vitals)},
            ],
            max_completion_tokens=150,
        )
        text = _clean(response.choices[0].message.content)
        if not text:
            logger.warning("Alert advice: LLM returned unusable text, using fallback")
            return _fallback(severity)

        cache.set(key, text, ADVICE_CACHE_SECONDS)
        return {"text": text, "source": "llm"}

    except Exception as e:
        logger.error(f"Alert advice generation failed, using fallback: {e}")
        return _fallback(severity)
