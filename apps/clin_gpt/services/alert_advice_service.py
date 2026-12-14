"""
alert_advice_service.py
───────────────────────
ClinGPT — one-line "what should the patient do now?" suggestion for alerts.

Called AFTER the Rule Engine has already decided an alert exists. The LLM never
decides whether to alert, or how severe it is. It only words one short English
sentence addressed to the patient: an action to take right now, plus when to
get help. For a critical alert the sentence tells the patient to call their
doctor or emergency services now. For a warning it tells them to contact their
doctor if the problem continues or they feel worse.

If the LLM call fails or returns unusable text, a fixed fallback sentence is
used, so an alert is not lost because of it. Accepted LLM text is cached for a
few minutes and reused for the same alert pattern.

Usage:
    from apps.clin_gpt.services.alert_advice_service import generate_alert_advice

    advice = generate_alert_advice(rule_result, patient_data)
    advice["text"]    # one line, for the patient's push notification
    advice["source"]  # "llm" | "cache" | "fallback"

generate_alert_advice() never raises.

Settings (config/settings.py):
    ALERT_ADVICE_MODEL             — model for this call
    ALERT_ADVICE_REASONING_EFFORT  — reasoning effort sent with the call
    ALERT_ADVICE_TEMPERATURE       — sampling temperature sent with the call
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
FALLBACK_ADVICE = {
    "critical": (
        "Stop what you are doing, sit down, and call your doctor or "
        "emergency services now."
    ),
    "warning": (
        "Sit down, rest, and check your reading again; contact your doctor if "
        "it stays abnormal or you feel worse."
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

_SYSTEM_PROMPT = (
    "You write a one-line instruction for a patient whose wearable just "
    "triggered a vital-sign alert. Rules:\n"
    "- Write in English. Output exactly ONE sentence of plain text, at most 25 "
    "words and 140 characters, addressed to the patient ('you').\n"
    "- Start with one safe action the patient can take right now.\n"
    "- If any alert is critical: after the action, tell the patient to call "
    "their doctor or emergency services now. Use the words 'call' and "
    "'emergency services'. Never ask them to wait or re-check before calling.\n"
    "- If all alerts are warnings: after the action, tell the patient to "
    "contact their doctor if it continues or they feel worse.\n"
    "- Choose the action from the reading that triggered the alert:\n"
    "  high heart rate: stop activity, sit and rest.\n"
    "  low heart rate: sit down and do not get up quickly.\n"
    "  low SpO2: sit upright. Only for a warning, you may also check the sensor "
    "  fit; never mention the sensor if any alert is critical.\n "
    "  fast breathing: sit upright and breathe slowly.\n"
    "  slow breathing: sit upright and have someone stay with you.\n"
    "  high blood pressure: sit and rest quietly.\n"
    "  low blood pressure: sit down and do not get up quickly.\n"
    "- With several alerts, choose an action that is safe for all of them.\n"
    "- Never suggest eating, drinking, lying flat, exercise, breathing into a "
    "bag, or taking anything.\n"
    "- Do not diagnose. Do not mention medications or doses. Do not write any "
    "digits or numbers. Do not mention AI, the system, a model, or rules."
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
            model=settings.ALERT_ADVICE_MODEL,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": _build_user_prompt(alerts, vitals)},
            ],
            max_completion_tokens=150,
            reasoning_effort=settings.ALERT_ADVICE_REASONING_EFFORT,
            temperature=settings.ALERT_ADVICE_TEMPERATURE,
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