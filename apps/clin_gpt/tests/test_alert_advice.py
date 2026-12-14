"""Tests for the one-line alert suggestion and the push wording. No database, no network."""
import hashlib
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from apps.clin_gpt.services import alert_advice_service as advice
from apps.clin_gpt.services import notification_service as ns

GOOD_CRITICAL = "Sit and rest, then call your doctor or emergency services now."
GOOD_WARNING = "Sit and rest; contact your doctor if it continues or you feel worse."


def _rule_result(severity="warning"):
    alert = {"parameter": "hr_bpm", "severity": severity, "message": "value is high"}
    return {"alerts": [alert], "highest_severity": severity}


class AlertAdviceTests(SimpleTestCase):

    def setUp(self):
        self.cache = MagicMock()
        self.cache.get.return_value = None
        self.client_mock = MagicMock()
        for patcher in (
            patch.object(advice, "cache", self.cache),
            patch.object(advice, "_get_client", return_value=self.client_mock),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run(self, llm_text, severity="warning"):
        response = MagicMock()
        response.choices[0].message.content = llm_text
        self.client_mock.chat.completions.create.return_value = response
        return advice.generate_alert_advice(_rule_result(severity), {"heart_rate": 115})

    def _assert_fallback(self, result, severity="warning"):
        self.assertEqual(result, {"text": advice.FALLBACK_ADVICE[severity], "source": "fallback"})

    def test_llm_exception_uses_fallback(self):
        self.client_mock.chat.completions.create.side_effect = RuntimeError("down")
        result = advice.generate_alert_advice(_rule_result("critical"), {})
        self._assert_fallback(result, "critical")

    def test_empty_or_short_text_uses_fallback(self):
        for text in (None, "", "   ", "Rest."):
            with self.subTest(text=text):
                self._assert_fallback(self._run(text))
        self.cache.set.assert_not_called()

    def test_blocked_words_use_fallback(self):
        for text in (
            "Rest for 5 minutes and contact your doctor.",
            "Take your medication and contact your doctor.",
            "Use your oxygen and sit upright.",
            "You may be having a heart attack, so sit down.",
            "The AI says you should sit down and rest.",
            "Our system suggests that you sit down and rest.",
        ):
            with self.subTest(text=text):
                self._assert_fallback(self._run(text))
        self.cache.set.assert_not_called()

    def test_more_than_one_sentence_or_line_uses_fallback(self):
        for text in (
            "Sit down and rest. Contact your doctor if it continues.",
            "Sit down and rest\ncontact your doctor if it continues.",
        ):
            with self.subTest(text=text):
                self._assert_fallback(self._run(text))

    def test_text_over_the_limit_is_rejected_not_cut(self):
        too_many_words = " ".join(["go"] * 26)
        too_many_chars = "Please " + "comfortably " * 12
        for text in (too_many_words, too_many_chars):
            with self.subTest(text=text):
                self._assert_fallback(self._run(text))

    def test_non_english_uses_fallback(self):
        self._assert_fallback(self._run("বসে বিশ্রাম নিন এবং ডাক্তারকে জানান।"))

    def test_critical_without_call_for_help_uses_fallback(self):
        for text in (GOOD_WARNING, "Sit down and call your doctor now."):
            with self.subTest(text=text):
                self._assert_fallback(self._run(text, "critical"), "critical")

    def test_critical_with_call_for_help_is_accepted(self):
        result = self._run(GOOD_CRITICAL, "critical")
        self.assertEqual(result, {"text": GOOD_CRITICAL, "source": "llm"})

    def test_warning_passes_without_emergency_wording(self):
        result = self._run(GOOD_WARNING)
        self.assertEqual(result, {"text": GOOD_WARNING, "source": "llm"})
        self.cache.set.assert_called_once()

    def test_cache_hit_returns_cache_source(self):
        self.cache.get.return_value = GOOD_WARNING
        result = advice.generate_alert_advice(_rule_result(), {})
        self.assertEqual(result, {"text": GOOD_WARNING, "source": "cache"})
        self.client_mock.chat.completions.create.assert_not_called()

    def test_no_alerts_uses_severity_fallback(self):
        result = advice.generate_alert_advice({"alerts": [], "highest_severity": "critical"}, {})
        self._assert_fallback(result, "critical")

    def test_unknown_severity_uses_warning_fallback(self):
        result = advice.generate_alert_advice({"alerts": [], "highest_severity": "odd"}, {})
        self._assert_fallback(result, "warning")

    @override_settings(OPENAI_MODEL="some-other-model")
    def test_pinned_model_and_settings_are_sent(self):
        self._run(GOOD_WARNING)
        sent = self.client_mock.chat.completions.create.call_args.kwargs
        self.assertEqual(sent["model"], settings.ALERT_ADVICE_MODEL)
        self.assertEqual(sent["reasoning_effort"], settings.ALERT_ADVICE_REASONING_EFFORT)
        self.assertEqual(sent["temperature"], settings.ALERT_ADVICE_TEMPERATURE)

    def test_rejection_logs_reason_only(self):
        with self.assertLogs(advice.logger, level="WARNING") as logs:
            self._run("Take your medication now please.")
        output = " ".join(logs.output)
        self.assertIn("medication_or_dose", output)
        self.assertNotIn("Take your medication", output)

    def test_fallbacks_pass_the_guard(self):
        for severity, text in advice.FALLBACK_ADVICE.items():
            with self.subTest(severity=severity):
                self.assertIsNone(advice._rejection_reason(text, severity))


class PushWordingTests(SimpleTestCase):

    def _send(self, summary, risk_level):
        with patch.object(ns, "_firebase_init_error", return_value=None), \
             patch.object(ns, "messaging") as messaging:
            messaging.send.return_value = "message-id"
            ns.send_alert_to_token("token", summary, risk_level)
        return messaging.Notification.call_args.kwargs

    def test_critical_title_and_body(self):
        sent = self._send(GOOD_CRITICAL, "critical")
        self.assertEqual(sent, {"title": "🚨 Your reading is critical", "body": GOOD_CRITICAL})

    def test_warning_title_and_body(self):
        sent = self._send(GOOD_WARNING, "warning")
        self.assertEqual(sent, {"title": "⚠️ Your reading needs attention", "body": GOOD_WARNING})

    def test_empty_summary_uses_fallback_body(self):
        for severity in ("critical", "warning"):
            with self.subTest(severity=severity):
                self.assertEqual(self._send("", severity)["body"], advice.FALLBACK_ADVICE[severity])

    def test_body_is_never_longer_than_150(self):
        self.assertEqual(len(self._send("x" * 400, "warning")["body"]), 150)


# SHA-256 of everything that shapes the alert text. See PromptChangeGuardTests.
EXPECTED_SETTINGS_HASH = "a210ff4092a4dc01a5e0db8b33d43f858febf8780ee74447b7ae289e5ea17a00"

def alert_advice_settings_hash() -> str:
    parts = [
        advice._SYSTEM_PROMPT,
        advice.FALLBACK_ADVICE["critical"],
        advice.FALLBACK_ADVICE["warning"],
        advice.MIN_ADVICE_CHARS,
        advice.MAX_ADVICE_CHARS,
        advice.MAX_ADVICE_WORDS,
        advice.BLOCKED_PATTERNS,
        advice.CRITICAL_REQUIRED_PATTERNS,
        settings.ALERT_ADVICE_MODEL,
        settings.ALERT_ADVICE_REASONING_EFFORT,
        settings.ALERT_ADVICE_TEMPERATURE,
    ]
    return hashlib.sha256(repr(parts).encode("utf-8")).hexdigest()


class PromptChangeGuardTests(SimpleTestCase):

    def test_alert_advice_settings_unchanged(self):
        self.assertEqual(
            alert_advice_settings_hash(),
            EXPECTED_SETTINGS_HASH,
            "alert advice settings changed: re-run the sample script (Step 4), "
            "then update this hash",
        )