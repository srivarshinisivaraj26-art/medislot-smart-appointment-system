from flask import Flask, jsonify, request, send_from_directory
import sqlite3
from pathlib import Path
from datetime import datetime, date, timedelta
import uuid

from family_schedule import create_family_schedule


app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "database.db"

VALID_STATUSES = [
    "Waiting",
    "Consulting",
    "Completed",
    "Cancelled"
]

DEFAULT_APPOINTMENT_DURATION = 30


# =====================================
# DATABASE CONNECTION
# =====================================

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


# =====================================
# DATABASE INITIALIZATION
# =====================================

def initialize_database():

    conn = get_db()

    try:

        # Create appointments table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_name TEXT NOT NULL,
                department TEXT NOT NULL,
                appointment_date TEXT NOT NULL,
                appointment_time TEXT NOT NULL,
                token INTEGER UNIQUE NOT NULL,
                status TEXT DEFAULT 'Waiting',
                doctor_name TEXT DEFAULT 'Not selected',
                family_booking_id TEXT,
                duration_minutes INTEGER DEFAULT 30
            )
        """)

        # Check existing columns
        appointment_columns = [
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(appointments)"
            ).fetchall()
        ]

        # Add missing columns
        if "status" not in appointment_columns:
            conn.execute("""
                ALTER TABLE appointments
                ADD COLUMN status TEXT DEFAULT 'Waiting'
            """)

        if "doctor_name" not in appointment_columns:
            conn.execute("""
                ALTER TABLE appointments
                ADD COLUMN doctor_name TEXT DEFAULT 'Not selected'
            """)

        if "family_booking_id" not in appointment_columns:
            conn.execute("""
                ALTER TABLE appointments
                ADD COLUMN family_booking_id TEXT
            """)

        if "duration_minutes" not in appointment_columns:
            conn.execute("""
                ALTER TABLE appointments
                ADD COLUMN duration_minutes INTEGER DEFAULT 30
            """)

        # Fix empty statuses
        conn.execute("""
            UPDATE appointments
            SET status = 'Waiting'
            WHERE status IS NULL OR TRIM(status) = ''
        """)

        # Fix empty durations
        conn.execute("""
            UPDATE appointments
            SET duration_minutes = 30
            WHERE duration_minutes IS NULL
               OR duration_minutes <= 0
        """)

        # Remove old department/date/time unique constraint.
        # Different doctors should be allowed to have
        # appointments at the same time.

        unique_indexes = conn.execute(
            "PRAGMA index_list(appointments)"
        ).fetchall()

        old_constraint_exists = False

        for index in unique_indexes:

            if index["unique"]:

                index_name = index["name"].replace('"', '""')

                index_columns = conn.execute(
                    f'PRAGMA index_info("{index_name}")'
                ).fetchall()

                column_names = [
                    row["name"] for row in index_columns
                ]

                if column_names == [
                    "department",
                    "appointment_date",
                    "appointment_time"
                ]:
                    old_constraint_exists = True
                    break

        if old_constraint_exists:

            conn.execute("""
                CREATE TABLE appointments_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_name TEXT NOT NULL,
                    department TEXT NOT NULL,
                    appointment_date TEXT NOT NULL,
                    appointment_time TEXT NOT NULL,
                    token INTEGER UNIQUE NOT NULL,
                    status TEXT DEFAULT 'Waiting',
                    doctor_name TEXT DEFAULT 'Not selected',
                    family_booking_id TEXT,
                    duration_minutes INTEGER DEFAULT 30
                )
            """)

            conn.execute("""
                INSERT INTO appointments_new (
                    id,
                    patient_name,
                    department,
                    appointment_date,
                    appointment_time,
                    token,
                    status,
                    doctor_name,
                    family_booking_id,
                    duration_minutes
                )
                SELECT
                    id,
                    patient_name,
                    department,
                    appointment_date,
                    appointment_time,
                    token,
                    status,
                    doctor_name,
                    family_booking_id,
                    duration_minutes
                FROM appointments
            """)

            conn.execute("DROP TABLE appointments")

            conn.execute("""
                ALTER TABLE appointments_new
                RENAME TO appointments
            """)

        # Create doctors table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS doctors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doctor_name TEXT NOT NULL,
                department TEXT NOT NULL,
                specialization TEXT,
                available_days TEXT,
                available_time TEXT
            )
        """)

        # Insert sample doctors if table is empty
        doctor_count = conn.execute(
            "SELECT COUNT(*) FROM doctors"
        ).fetchone()[0]

        if doctor_count == 0:

            sample_doctors = [
                (
                    "Dr. Arun Kumar",
                    "Cardiology",
                    "Heart Specialist",
                    "Monday, Wednesday, Friday",
                    "09:00 AM - 01:00 PM"
                ),
                (
                    "Dr. Priya Sharma",
                    "Dermatology",
                    "Skin Specialist",
                    "Monday, Tuesday, Thursday",
                    "10:00 AM - 02:00 PM"
                ),
                (
                    "Dr. Ravi Kumar",
                    "Orthopedics",
                    "Bone and Joint Specialist",
                    "Tuesday, Thursday, Saturday",
                    "09:00 AM - 01:00 PM"
                ),
                (
                    "Dr. Meena Devi",
                    "Pediatrics",
                    "Child Specialist",
                    "Monday, Wednesday, Friday",
                    "10:00 AM - 02:00 PM"
                ),
                (
                    "Dr. Karthik Raj",
                    "General Medicine",
                    "General Physician",
                    "Monday to Saturday",
                    "09:00 AM - 04:00 PM"
                )
            ]

            conn.executemany("""
                INSERT INTO doctors (
                    doctor_name,
                    department,
                    specialization,
                    available_days,
                    available_time
                )
                VALUES (?, ?, ?, ?, ?)
            """, sample_doctors)

        # Add Neurology doctor if missing
        neurology_doctor = conn.execute("""
            SELECT id FROM doctors
            WHERE doctor_name = ?
            AND department = ?
        """, (
            "Dr. Suresh Kumar",
            "Neurology"
        )).fetchone()

        if not neurology_doctor:

            conn.execute("""
                INSERT INTO doctors (
                    doctor_name,
                    department,
                    specialization,
                    available_days,
                    available_time
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                "Dr. Suresh Kumar",
                "Neurology",
                "Brain and Nerve Specialist",
                "Monday, Wednesday, Friday",
                "09:00 AM - 01:00 PM"
            ))

        # Family booking records
        conn.execute("""
            CREATE TABLE IF NOT EXISTS family_bookings (
                family_booking_id TEXT PRIMARY KEY,
                booking_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                member_count INTEGER NOT NULL,
                total_clinic_time_minutes INTEGER NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# =====================================
# TIME AND BOOKING HELPERS
# =====================================

def parse_appointment_time(time_value):
    return datetime.strptime(
        time_value,
        "%I:%M %p"
    )


def has_appointment_overlap(
    conn,
    doctor_name,
    appointment_date,
    start_time,
    end_time,
    exclude_id=None
):
    """
    Checks whether the requested time interval overlaps
    another non-cancelled appointment for the same doctor.
    """

    rows = conn.execute("""
        SELECT id, appointment_time, duration_minutes
        FROM appointments
        WHERE doctor_name = ?
        AND appointment_date = ?
        AND status != 'Cancelled'
    """, (
        doctor_name,
        appointment_date
    )).fetchall()

    for row in rows:

        if exclude_id is not None and row["id"] == exclude_id:
            continue

        existing_start = parse_appointment_time(
            row["appointment_time"]
        )

        duration = row["duration_minutes"] or 30

        existing_end = existing_start + timedelta(
            minutes=duration
        )

        # Overlap condition
        if start_time < existing_end and existing_start < end_time:
            return True

    return False


def check_doctor_slot(
    conn,
    doctor_name,
    department,
    date_value,
    start_time,
    duration_minutes=30
):
    """
    Checks doctor, working day, working hours,
    and the complete appointment duration.
    """

    try:
        selected_date = datetime.strptime(
            date_value,
            "%Y-%m-%d"
        ).date()

        selected_start = datetime.strptime(
            start_time,
            "%I:%M %p"
        )

    except ValueError:
        return "Invalid appointment date or time."

    if selected_date < date.today():
        return "Past appointment dates are not allowed."

    selected_end = selected_start + timedelta(
        minutes=duration_minutes
    )

    doctor = conn.execute("""
        SELECT * FROM doctors
        WHERE doctor_name = ?
        AND department = ?
    """, (
        doctor_name,
        department
    )).fetchone()

    if not doctor:
        return "Invalid doctor selection."

    # Check working day
    appointment_day = selected_date.strftime("%A")
    available_days = doctor["available_days"] or ""

    if available_days.strip().lower() == "monday to saturday":

        day_available = appointment_day != "Sunday"

    else:

        available_day_list = [
            day.strip().lower()
            for day in available_days.split(",")
        ]

        day_available = (
            appointment_day.lower() in available_day_list
        )

    if not day_available:

        return (
            f"{doctor_name} is not available on "
            f"{appointment_day}."
        )

    # Check complete working time
    available_time = doctor["available_time"] or ""

    try:

        start_text, end_text = available_time.split(" - ")

        doctor_start = datetime.strptime(
            start_text.strip(),
            "%I:%M %p"
        )

        doctor_end = datetime.strptime(
            end_text.strip(),
            "%I:%M %p"
        )

    except ValueError:
        return "Doctor availability time is incorrectly configured."

    if (
        selected_start < doctor_start
        or selected_end > doctor_end
    ):
        return (
            f"{doctor_name} is available from "
            f"{available_time}."
        )

    return None


# Keep the original helper name for compatibility
def check_doctor_availability(
    conn,
    doctor_name,
    department,
    date_value,
    time_value
):
    return check_doctor_slot(
        conn,
        doctor_name,
        department,
        date_value,
        time_value,
        DEFAULT_APPOINTMENT_DURATION
    )


def get_next_token(conn):

    last = conn.execute("""
        SELECT MAX(token) AS last_token
        FROM appointments
    """).fetchone()

    return max(
        101,
        last["last_token"] or 101
    ) + 1


# =====================================
# HOME PAGE
# =====================================

@app.route("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")


# =====================================
# GET ALL DOCTORS
# =====================================

@app.route("/api/doctors", methods=["GET"])
def get_doctors():

    conn = get_db()

    try:

        department = request.args.get(
            "department",
            ""
        ).strip()

        if department:

            rows = conn.execute("""
                SELECT * FROM doctors
                WHERE department = ?
                ORDER BY doctor_name ASC
            """, (department,)).fetchall()

        else:

            rows = conn.execute("""
                SELECT * FROM doctors
                ORDER BY department, doctor_name
            """).fetchall()

        return jsonify([
            dict(row) for row in rows
        ])

    finally:
        conn.close()


# =====================================
# ADD DOCTOR
# =====================================

@app.route("/api/doctors", methods=["POST"])
def add_doctor():

    data = request.get_json(silent=True) or {}

    doctor_name = str(
        data.get("doctor_name", "")
    ).strip()

    department = str(
        data.get("department", "")
    ).strip()

    specialization = str(
        data.get("specialization", "")
    ).strip()

    available_days = str(
        data.get("available_days", "")
    ).strip()

    available_time = str(
        data.get("available_time", "")
    ).strip()

    if not doctor_name or not department:

        return jsonify({
            "error": "Doctor name and department are required."
        }), 400

    conn = get_db()

    try:

        cursor = conn.execute("""
            INSERT INTO doctors (
                doctor_name,
                department,
                specialization,
                available_days,
                available_time
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            doctor_name,
            department,
            specialization,
            available_days,
            available_time
        ))

        conn.commit()

        return jsonify({
            "message": "Doctor added successfully!",
            "doctor_id": cursor.lastrowid
        }), 201

    finally:
        conn.close()


# =====================================
# GET ALL APPOINTMENTS
# =====================================

# =====================================
# GET ALL APPOINTMENTS
# SORTED BY DATE AND TIME
# =====================================

@app.route("/api/appointments", methods=["GET"])
def get_appointments():

    conn = get_db()

    try:

        rows = conn.execute("""
            SELECT * FROM appointments
            ORDER BY
                appointment_date ASC,
                appointment_time ASC,
                id ASC
        """).fetchall()

        return jsonify([
            dict(row) for row in rows
        ])

    finally:
        conn.close()


# =====================================
# INDIVIDUAL APPOINTMENT BOOKING
# =====================================

@app.route("/api/appointments", methods=["POST"])
def book_appointment():

    data = request.get_json(silent=True) or {}

    name = str(
        data.get("patient_name", "")
    ).strip()

    department = str(
        data.get("department", "")
    ).strip()

    date_value = str(
        data.get("appointment_date", "")
    ).strip()

    time_value = str(
        data.get("appointment_time", "")
    ).strip()

    doctor_name = str(
        data.get("doctor_name", "")
    ).strip()

    if not all([
        name,
        department,
        date_value,
        time_value,
        doctor_name
    ]):

        return jsonify({
            "error": "Please complete all fields and select a doctor."
        }), 400

    conn = get_db()

    try:

        availability_error = check_doctor_slot(
            conn,
            doctor_name,
            department,
            date_value,
            time_value,
            DEFAULT_APPOINTMENT_DURATION
        )

        if availability_error:

            return jsonify({
                "error": availability_error
            }), 400

        start_datetime = parse_appointment_time(time_value)

        end_datetime = start_datetime + timedelta(
            minutes=DEFAULT_APPOINTMENT_DURATION
        )

        overlap = has_appointment_overlap(
            conn,
            doctor_name,
            date_value,
            start_datetime,
            end_datetime
        )

        if overlap:

            return jsonify({
                "error": "This doctor's appointment time overlaps with another booking."
            }), 409

        token = get_next_token(conn)

        conn.execute("""
            INSERT INTO appointments (
                patient_name,
                department,
                appointment_date,
                appointment_time,
                token,
                status,
                doctor_name,
                duration_minutes
            )
            VALUES (?, ?, ?, ?, ?, 'Waiting', ?, ?)
        """, (
            name,
            department,
            date_value,
            time_value,
            token,
            doctor_name,
            DEFAULT_APPOINTMENT_DURATION
        ))

        conn.commit()

        return jsonify({
            "message": "Appointment booked successfully!",
            "token": token,
            "doctor_name": doctor_name,
            "status": "Waiting"
        }), 201

    except sqlite3.IntegrityError:

        conn.rollback()

        return jsonify({
            "error": "This appointment could not be saved because of a database conflict."
        }), 409

    finally:
        conn.close()


# =====================================
# FAMILY APPOINTMENT BOOKING
# =====================================

@app.route("/api/family-appointments", methods=["POST"])
def book_family_appointments():

    data = request.get_json(silent=True) or {}

    appointment_date = str(
        data.get("appointment_date", "")
    ).strip()

    start_time = str(
        data.get("start_time", "")
    ).strip()

    family_members = data.get("family_members", [])

    if not appointment_date or not start_time:

        return jsonify({
            "error": "Appointment date and start time are required."
        }), 400

    if not isinstance(family_members, list) or not family_members:

        return jsonify({
            "error": "Please add at least one family member."
        }), 400

    try:

        selected_date = datetime.strptime(
            appointment_date,
            "%Y-%m-%d"
        ).date()

        selected_time = datetime.strptime(
            start_time,
            "%H:%M"
        )

    except ValueError:

        return jsonify({
            "er