from datetime import timedelta

from django.db import connections

from .validation_service import VITAL_RANGES

# inteam column -> pipeline field
COLUMNS = {
    "heart_rate": "hr_bpm",
    "spo2": "oxygen_spo2_pct",
    "temperature_f": "temperature_f",
    "systolic_bp": "sbp_mmhg",
    "diastolic_bp": "dbp_mmhg",
}


def _age_group(age):
    if age is None:
        return None
    for limit, label in ((15, "0-15"), (30, "16-30"), (45, "31-45"),
                         (60, "46-60"), (75, "61-75")):
        if age <= limit:
            return label
    return "76+"


def fetch_patient_data(patient_id):
    with connections["inteam_db"].cursor() as cursor:
        cursor.execute(
            """
            SELECT TIMESTAMPDIFF(YEAR, u.date_of_birth, CURDATE()), u.gender
            FROM patients p
            LEFT JOIN users u ON u.id = p.user_id
            WHERE p.id = %s
            """,
            [patient_id],
        )
        person = cursor.fetchone()
        if not person:
            return None

        cursor.execute(
            f"""
            SELECT id, created_at, {", ".join(COLUMNS)}
            FROM sensordatas
            WHERE patient_id = %s
            ORDER BY id DESC
            LIMIT 200
            """,
            [patient_id],
        )
        rows = cursor.fetchall()

    if not rows:
        return None

    latest_id, latest_time = rows[0][0], rows[0][1]
    vitals = {}

    # newest valid value of each vital, within 24 hours of the latest row
    for row in rows:
        if latest_time and row[1] and latest_time - row[1] > timedelta(hours=24):
            break
        for field, text in zip(COLUMNS.values(), row[2:]):
            if field in vitals:
                continue
            try:
                value = float(text)
            except (TypeError, ValueError):
                continue
            low, high, _ = VITAL_RANGES[field]
            if low <= value <= high:
                vitals[field] = value

    age, gender = person
    demographics = {}
    if age is not None:
        demographics["age_group"] = _age_group(age)
    if gender:
        demographics["biological_sex"] = "other" if gender == "Others" else gender.lower()

    return {
        "vitals": {**vitals, "demographics": demographics},
        "recorded_at": latest_time,
        "row_id": latest_id,
    }