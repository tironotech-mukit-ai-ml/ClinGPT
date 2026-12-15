# ClinGPT API

This document is the contract for callers of the ClinGPT service (the Rex API, the Laravel EMR, the mobile app and test teams). It describes what the code does today.

## Overview

The service has two authenticated endpoints and one open health check.

| Method | Path | Purpose | Auth |
|---|---|---|---|
| POST | `/api/v1/clin-gpt/sensor-webhook/` | Send one sensor reading. If a monitored vital is abnormal, the service sends one push notification to the patient's phone. | `X-Webhook-Secret` |
| GET | `/api/v1/clin-gpt/analyze-patient/<patient_id>/` | Get the full AI vitals report for one patient (latest stored reading). | `X-Webhook-Secret` |
| GET | `/health/` | Liveness check. Returns HTTP 200 and JSON with `status`, `service`, `version` and `timestamp`. Check it on the server (`http://localhost:8001/health/`): the public address does not forward it to ClinGPT. | none |

Base URL pattern: `https://<HOST>`. Every example in this document uses the placeholder `<HOST>`. Ask the ClinGPT operator for the real host.

## Authentication

Both endpoints require the header `X-Webhook-Secret` with the shared secret.

```
X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>
```

- The same secret protects both endpoints.
- The check is **fail closed**. If the server has no secret configured, every request is rejected.
- A missing header, a wrong value and an unconfigured server all return the same response, so a caller cannot tell them apart:

```
HTTP 401
{"success": false, "message": "Unauthorized"}
```

- The secret is compared in constant time and is never written to the logs.
- Keep the secret out of source code, tickets and chat messages. The operator rotates it (see `docs/RUNBOOK.md`); callers must then change the header value at the agreed time.

## Request format

- Send a JSON object with the header `Content-Type: application/json`. The service accepts only JSON bodies; any other content type gets HTTP 415.
- All responses are JSON.
- `timestamp` values in responses are the server's local time in ISO 8601 format, without a timezone offset.

## Common errors

Errors produced by the two endpoints use this shape:

```
{"success": false, "message": "<what went wrong>"}
```

Some add keys such as `errors` or `ignored_fields`; each endpoint section lists them.

Errors produced by the framework before the endpoint code runs use `{"detail": "..."}` instead:

| HTTP | When | Body |
|---|---|---|
| 401 | Missing or wrong `X-Webhook-Secret` | `{"success": false, "message": "Unauthorized"}` |
| 405 | Wrong HTTP method (for example GET on the webhook). This is returned before the secret is checked. | `{"detail": "Method \"GET\" not allowed."}` |
| 400 | The body is not valid JSON (sent with a valid secret) | `{"detail": "JSON parse error - ..."}` |
| 415 | The body is not sent as JSON (sent with a valid secret) | `{"detail": "Unsupported media type ..."}` |
| 404 | `analyze-patient` path with a non-numeric patient id | A standard Django 404 page (not JSON) |
## POST sensor-webhook

`POST /api/v1/clin-gpt/sensor-webhook/`

Send one sensor reading. The service checks the vitals against fixed clinical thresholds (the Rule Engine). If at least one monitored vital is abnormal, it writes a one-line suggestion for the patient and sends **one** push notification to the FCM token you supplied. If nothing is abnormal, nothing is sent.

Things to know before you integrate:

- The service does **not** store the reading and does **not** look up the patient. The push goes to the `fcm_token` in the request.
- The request is **not idempotent**. Sending the same reading twice sends two pushes. The service does not retry.
- Doctor and guardian alerts are **not** sent by this service. They are the mobile team's responsibility.
- Temperature is accepted but never triggers an alert.

### Request body

Send a JSON object. Only `device_id` is required. Every vital is optional, so a partial reading (for example only `heart_rate`) is accepted. Unknown extra fields are ignored.

| Field | Type | Required | Valid range | Meaning |
|---|---|---|---|---|
| `device_id` | string or number | yes | any non-empty value (`0`, `""` and `null` count as missing) | Device identifier. Returned unchanged in the response. |
| `fcm_token` | string | no, but needed for a push | not validated by the service | FCM registration token of the patient's phone. If an alert happens and the token is missing or empty, no push is sent (`notification_status` is `skipped`). |
| `patient_id` | number or string | no | not validated | Returned unchanged in the response. When present, the push carries it as `patient_ref` (`patient_id=<id>`). |
| `heart_rate` | whole number | no | 20 to 300 (bpm) | Heart rate. |
| `spo2` | whole number | no | 0 to 100 (%) | Oxygen saturation. |
| `respiratory_rate` | whole number | no | 5 to 60 (breaths/min) | Respiratory rate. This is the only accepted name; there is no alias. |
| `systolic_bp` | whole number | no | 50 to 300 (mmHg) | Systolic blood pressure. |
| `diastolic_bp` | whole number | no | 30 to 200 (mmHg) | Diastolic blood pressure. |
| `temperature_f` | number | no | 90 to 110 (degrees Fahrenheit) | Temperature. Validated but never triggers an alert, and does not count as a monitored vital. |

Number formats: `72` and `"72"` are both accepted, and `72.0` is read as `72`. A fractional value such as `72.5` for a whole-number field is a wrong type (see below).

### How vitals are handled

| Situation | Result |
|---|---|
| A vital is missing, `null`, `""` or only spaces | Ignored silently. It does not appear in `ignored_fields`. |
| A vital has the wrong type (for example `"abc"`, `72.5` for `heart_rate`, `true`, a list) | The whole request is rejected with HTTP 400 `Invalid vital value`. `errors` names each field. |
| A vital is a number outside its valid range (including `0` for `heart_rate`) | That vital is dropped and listed in `ignored_fields` with the reason. The other vitals are still evaluated. |
| Both blood pressure values are sent and systolic is not greater than diastolic | Both are dropped and both are listed in `ignored_fields`. |
| Sending only one blood pressure value | Accepted. |
| No monitored vital is left after the checks above (only `device_id`, only `temperature_f`, or everything dropped) | HTTP 400 `No vitals provided`. |

Keys in `errors` and `ignored_fields` use the request field names (for example `respiratory_rate`, not an internal name).

### Error responses (HTTP 400)

The checks run in this order: secret, `device_id`, wrong types, then "no vitals".

```json
{"success": false, "message": "device_id is required"}
```

```json
{
  "success": false,
  "message": "Invalid vital value",
  "errors": {"heart_rate": "A valid integer is required."},
  "ignored_fields": {}
}
```

```json
{
  "success": false,
  "message": "No vitals provided",
  "ignored_fields": {"heart_rate": "Ensure this value is less than or equal to 300."}
}
```

### Success response (HTTP 200)

```json
{
  "success": true,
  "device_id": "9090",
  "patient_id": 123,
  "highest_severity": "critical",
  "suggestion": "Stop what you are doing, sit down, and call your doctor or emergency services now.",
  "notification": {"sent": 1, "failed": 0, "message_id": "projects/<project>/messages/<id>"},
  "notification_status": "sent",
  "notification_error": null,
  "ignored_fields": {},
  "timestamp": "2026-01-01T12:00:00.000000"
}
```

| Key | Type | Meaning |
|---|---|---|
| `success` | boolean | Always `true` on HTTP 200. |
| `device_id` | as sent | Echo of the request. |
| `patient_id` | as sent, or `null` | Echo of the request. |
| `highest_severity` | string | `none`, `warning` or `critical`. Decided only by the Rule Engine. |
| `suggestion` | string or `null` | One-line advice for the patient. `null` when `highest_severity` is `none`. |
| `notification` | object or `null` | Raw result of the push attempt (shapes below). `null` when no push was attempted, or when sending raised an unexpected error. |
| `notification_status` | string | `sent`, `failed`, `skipped` or `not_required`. See the next table. |
| `notification_error` | string or `null` | Why the push failed. `null` unless the status is `failed`. |
| `ignored_fields` | object | Dropped out-of-range vitals: request field name to reason. `{}` when nothing was dropped. |
| `timestamp` | string | Server local time, ISO 8601, no timezone offset. |

Shapes of `notification`:

| Case | Value |
|---|---|
| Sent | `{"sent": 1, "failed": 0, "message_id": "..."}` |
| No token | `{"sent": 0, "failed": 0, "skipped": true, "reason": "no_token"}` |
| Token no longer valid | `{"sent": 0, "failed": 1, "stale_token": true, "error": "NotRegistered"}` |
| Server cannot start Firebase | `{"sent": 0, "failed": 1, "error": "firebase_init_failed: <reason>"}` |
| Other Firebase error | `{"sent": 0, "failed": 1, "error": "<error text>"}` |

### notification_status

**HTTP 200 does not mean the push arrived.** Always read `notification_status`.

| Value | Meaning | What the caller must do |
|---|---|---|
| `not_required` | `highest_severity` is `none`. Nothing was sent. | Nothing. |
| `sent` | Firebase accepted the message for delivery. This is not proof that the phone displayed it. | Nothing. |
| `skipped` | There was an alert but the request had no `fcm_token`. **No push was sent.** | Include a valid `fcm_token` in every request. |
| `failed` | There was an alert but the push was not sent. `notification_error` says why. | See below. |

When the status is `failed`:

- `notification_error` is `NotRegistered`: the token is stale (for example the app was reinstalled or the token was refreshed). The app must obtain a new FCM token and send it with the next request. This alert was **not** delivered.
- `notification_error` starts with `firebase_init_failed`: a server-side problem. Tell the ClinGPT operator. This alert was **not** delivered.
- Any other text: the error returned by Firebase or by the server. If it continues with a valid token, tell the operator.

### The push notification

The phone receives one notification per request, only on alert:

| Part | Content |
|---|---|
| Title | `Your reading is critical` for `critical`, `Your reading needs attention` for `warning` (each starts with an emoji). |
| Body | The `suggestion` text, cut at 150 characters. |
| Data | `risk_level` (`critical` or `warning`) and `patient_ref` (`patient_id=<id>`, or an empty string when `patient_id` was not sent). |

### The suggestion text

- It is one English sentence of at most 140 characters, written to the patient ("you"), with no numbers.
- It is for the **patient only**. Messages for doctors and guardians are the mobile team's.
- The Rule Engine alone decides whether there is an alert and how severe it is. A language model only words the sentence.
- If the model fails or returns unusable text, the service uses a fixed sentence instead, so an alert is never lost. The response does not say which one was used.
## GET analyze-patient

`GET /api/v1/clin-gpt/analyze-patient/<patient_id>/`

Returns the full AI vitals report for one patient, based on that patient's **most recent stored reading**. It is called by the Laravel EMR. It has no request body and no query parameters.

Things to know before you integrate:

- `<patient_id>` is the patient's id in the EMR (a whole number). ClinGPT finds the patient by matching it to the external patient reference it stores.
- The report reads ClinGPT's own Postgres database (the `patients` and `vital_readings` tables), **not** the sensor-webhook request and not the Laravel database. The patient is matched by `external_patient_ref`. The Rex team's data feed puts patients and readings into those tables; ClinGPT does not run that feed. The sensor-webhook does not store readings, so sending a reading to the webhook does not make it appear in this report. If the patient or the readings are not in the ClinGPT database, the endpoint returns 404.
- The report is generated by a language model and therefore takes seconds, not milliseconds. Set your client timeout to at least 60 seconds.
- A report is cached for one hour for each patient and latest reading. When the latest reading changes, a new report is generated. Whether the cache is shared between server workers depends on the server's `CACHE_BACKEND` setting.
- The report is clinical decision support. A licensed professional must review it before any clinical action (the response says so in `disclaimer`).

### How it works

1. Find the patient and the latest reading (404 if either is missing).
2. Return the cached report if the latest reading is unchanged.
3. Validate the stored reading (422 if it fails).
4. Run the Rule Engine, then the similar-case search and the risk model. If the search or the risk model fails, the report is still produced without them.
5. Ask the language model for the report (502 or 504 if that fails).

### Success response (HTTP 200)

```json
{
  "success": true,
  "data": {
    "summary": "...",
    "concerns": ["..."],
    "recommendations": ["..."],
    "risk_level": "moderate",
    "confidence": "medium",
    "patient_id": 123,
    "reading_recorded_at": "2026-01-01T12:00:00+00:00",
    "highest_severity": "warning",
    "rule_engine_alerts": ["..."],
    "ml_prediction": {"risk_label": "medium", "risk_score": 0.42, "class_probabilities": {"low": 0.3, "medium": 0.5, "high": 0.2}},
    "disclaimer": "This is an AI-generated recommendation ...",
    "model": "<model name>",
    "cached": false,
    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    "rag_enabled": false,
    "sources": [],
    "guardrails": {"enabled": true, "input_phi_detected": 0, "output_phi_detected": 0, "phi_types_detected": []}
  },
  "timestamp": "2026-01-01T12:00:00.000000"
}
```

The values above are illustrative. The keys inside `data` come from two places:

| Key | Type | Meaning |
|---|---|---|
| `summary` | string | Short overview of the patient's status. Written by the language model. |
| `concerns` | list of strings | Clinical concerns. Written by the language model. |
| `recommendations` | list of strings | Suggested actions for the clinician. Written by the language model. |
| `risk_level` | string | Requested values: `low`, `moderate`, `high`, `critical`. Written by the language model. |
| `confidence` | string | Requested values: `low`, `medium`, `high`. Written by the language model. |
| `patient_id` | number | The id from the URL. |
| `reading_recorded_at` | string | When the reading used for this report was recorded (ISO 8601). |
| `highest_severity` | string | `none`, `warning` or `critical`, from the Rule Engine. |
| `rule_engine_alerts` | list of strings | Human-readable Rule Engine alert messages. Empty when there are none. |
| `ml_prediction` | object | `risk_label`, `risk_score` and `class_probabilities` from the risk model. The values are `null` if the model step failed. |
| `disclaimer` | string | Fixed clinical-review notice. |
| `model` | string | Model that wrote the report. |
| `cached` | boolean | `true` when the report was served from the cache. |
| `usage` | object | Token counts for the model call. |
| `rag_enabled`, `sources` | boolean, list | Always `false` and `[]` for this report. |
| `guardrails` | object | Whether PHI checks ran and how many items they found in the input and the output. |

The five keys written by the language model (`summary` to `confidence`) are requested in the prompt but not enforced by the service, so treat any of them as possibly missing and do not rely on exact wording.

### Error responses

All error bodies have `"success": false`.

| HTTP | `message` | When |
|---|---|---|
| 401 | `Unauthorized` | Missing or wrong `X-Webhook-Secret`. |
| 404 | `No patient found for patient_id=<id>` | The patient is not in the ClinGPT database (no patient has this id as `external_patient_ref`). |
| 404 | `No vitals recorded yet for patient_id=<id>` | The patient is in the ClinGPT database but has no stored reading. |
| 422 | `Latest vitals for this patient failed validation` | The stored reading is invalid. The body also has `errors`, a list of strings. |
| 502 | `AI service error. Please try again.` | The language model call failed. The body also has `"error": "External API error"`. Retrying later is safe. |
| 504 | `Request timed out. Please try again.` | The language model call timed out. The body also has `"error": "API timeout"`. Retrying later is safe. |
| 500 | `An unexpected error occurred. Please try again.` | Any other server error. The body also has `"error": "Internal server error"`. |
## Examples

All examples use placeholders. Replace `<HOST>`, `<WEBHOOK_SHARED_SECRET>` and `<FCM_TOKEN>` with the real values. A critical reading sends a **real push** to the phone that owns the token, so test only with a test phone. The examples use `curl.exe` in Windows PowerShell; a Linux or macOS version is at the end.

With the current default thresholds, `heart_rate` 170 is critical and 72 is normal.

### Set up the placeholders

```powershell
$base   = 'https://<HOST>'
$secret = '<WEBHOOK_SHARED_SECRET>'
$fcm    = '<FCM_TOKEN>'
```

### Send a critical reading

```powershell
$body = @{ device_id = '9090'; fcm_token = $fcm; patient_id = 123; heart_rate = 170 } | ConvertTo-Json -Compress
$body | curl.exe -sS -X POST "$base/api/v1/clin-gpt/sensor-webhook/" -H "Content-Type: application/json" -H "X-Webhook-Secret: $secret" --data-binary "@-"
```

Expected: HTTP 200 with `"highest_severity": "critical"`, a `suggestion` text, and `"notification_status": "sent"` when the token is valid. With an invalid token you still get HTTP 200, but `notification_status` is `failed` and `notification_error` says why.

### Send a normal reading

```powershell
$body = @{ device_id = '9090'; fcm_token = $fcm; heart_rate = 72 } | ConvertTo-Json -Compress
$body | curl.exe -sS -X POST "$base/api/v1/clin-gpt/sensor-webhook/" -H "Content-Type: application/json" -H "X-Webhook-Secret: $secret" --data-binary "@-"
```

Expected: HTTP 200 with `"highest_severity": "none"`, `"suggestion": null` and `"notification_status": "not_required"`. No push is sent.

### Partial reading with an out-of-range value

```powershell
$body = @{ device_id = '9090'; fcm_token = $fcm; heart_rate = 72; spo2 = 101 } | ConvertTo-Json -Compress
$body | curl.exe -sS -X POST "$base/api/v1/clin-gpt/sensor-webhook/" -H "Content-Type: application/json" -H "X-Webhook-Secret: $secret" --data-binary "@-"
```

Expected: HTTP 200. `spo2` is listed in `ignored_fields` and `heart_rate` is still evaluated.

### Missing secret

```powershell
curl.exe -sS -o NUL -w "%{http_code}" -X POST "$base/api/v1/clin-gpt/sensor-webhook/" -H "Content-Type: application/json" --data-binary "{}"
```

Expected: `401`.

### Get a patient report

```powershell
curl.exe -sS --max-time 90 "$base/api/v1/clin-gpt/analyze-patient/123/" -H "X-Webhook-Secret: $secret"
```

Expected: HTTP 200 with `"success": true` and the report in `data`, or HTTP 404 if no patient with that id has stored readings.

### Health check

```powershell
# /health/ is not forwarded by the public address. On the server run: curl -fsS http://localhost:8001/health/
```

Expected on the server: HTTP 200 with `{"status": "healthy", ...}` and no secret needed. The public address does not forward this path. To check that the public address reaches ClinGPT, call `analyze-patient` without the secret and expect HTTP 401.

### Same call with Invoke-RestMethod

```powershell
$h = @{ 'X-Webhook-Secret' = $secret }
Invoke-RestMethod -Method Post -Uri "$base/api/v1/clin-gpt/sensor-webhook/" -Headers $h -ContentType 'application/json' -Body $body
```

`Invoke-RestMethod` raises an error for 4xx and 5xx responses instead of returning the body.

### Same call with curl on Linux or macOS

```bash
curl -sS -X POST "https://<HOST>/api/v1/clin-gpt/sensor-webhook/" \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>" \
  -d '{"device_id": "9090", "fcm_token": "<FCM_TOKEN>", "patient_id": 123, "heart_rate": 170}'
```
## Who sends what

| Party | Responsibility |
|---|---|
| Rex API | Calls `sensor-webhook` with every new sensor reading, with the `X-Webhook-Secret` header. Includes `device_id` and, for the push, the patient's `fcm_token` (and `patient_id` when known). Reads `notification_status` in the response and does not assume HTTP 200 means the push was delivered. Also puts patients and readings into the ClinGPT database (tables `patients` and `vital_readings`, patient matched by `external_patient_ref`) so that `analyze-patient` can find them. |
| Mobile app and mobile team | Provides a current FCM token for each patient's phone and sends a new one when the app reports `NotRegistered`. Shows the push to the patient. Sends the **doctor and guardian alerts** (this service does not). |
| Laravel EMR | Calls `analyze-patient/<patient_id>/` with the `X-Webhook-Secret` header and shows the report to clinicians. Allows at least 60 seconds for the call. |
| ClinGPT service | Checks the secret, validates vitals, runs the Rule Engine, writes the one-line patient suggestion, sends one push to the supplied token, and builds the patient report from the latest stored reading. |
| ClinGPT operator | Owns the shared secret, the Firebase credentials and the OpenAI key; rotates the secret with the callers at an agreed time; does not run the data feed for `analyze-patient` (the Rex team owns it). See `docs/RUNBOOK.md`. |

What this service does **not** do:

- It does not send doctor or guardian notifications.
- It does not store webhook readings.
- It does not check that an `fcm_token` is valid before sending.
- It does not retry a failed push. Every request that has an alert sends one new push.
- It does not raise an alert for temperature.

The suggestion text is written for the **patient** only.

## Source of truth

This document describes the code in `apps/clin_gpt/views.py` (both endpoints), `apps/clin_gpt/auth.py` (the secret check), `apps/clin_gpt/services/sensor_service.py` (vital names and ranges), `apps/clin_gpt/services/notification_service.py` (the push) and `apps/clin_gpt/services/alert_advice_service.py` (the suggestion). If one of these changes, update this document in the same commit.
