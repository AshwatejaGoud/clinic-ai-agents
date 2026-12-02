"""SQLite database for the clinic AI team.

Multi-tenant: every row belongs to a clinic_id (like the ASVIAN Pro dashboard).
In production this would be PostgreSQL (Supabase / Cloud SQL) with row-level security.
"""
import json
import random
import sqlite3
from datetime import date, datetime, timedelta

from app.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS clinics (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, specialty TEXT NOT NULL, city TEXT NOT NULL,
    owner_name TEXT NOT NULL, owner_phone TEXT NOT NULL, tone TEXT NOT NULL,
    review_link TEXT NOT NULL, followup_rules TEXT NOT NULL      -- JSON: service -> {next_step, days}
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, name TEXT NOT NULL,
    price INTEGER NOT NULL, minutes INTEGER NOT NULL, insurance_covered INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, name TEXT NOT NULL, specialty TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, name TEXT NOT NULL,
    phone TEXT NOT NULL, preferred_channel TEXT NOT NULL DEFAULT 'whatsapp', insurer TEXT,
    last_visit TEXT, recall_due TEXT, opted_out INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, doctor_id INTEGER NOT NULL,
    start_time TEXT NOT NULL, is_booked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, slot_id INTEGER NOT NULL,
    patient_id INTEGER NOT NULL, service TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed',      -- confirmed | cancelled | completed | no_show
    source TEXT NOT NULL DEFAULT 'front_desk', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS waitlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, patient_id INTEGER NOT NULL,
    service TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'waiting', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
    source TEXT NOT NULL, interest TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL, replied_at TEXT, booked_at TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, patient_id INTEGER, lead_id INTEGER,
    contact_name TEXT NOT NULL, channel TEXT NOT NULL,       -- whatsapp | instagram | facebook | web | email | sms
    handled_by TEXT NOT NULL DEFAULT 'ai', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL,
    direction TEXT NOT NULL, sender TEXT NOT NULL, body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',            -- sent | pending_approval | scheduled
    meta TEXT, scheduled_for TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, patient_id INTEGER NOT NULL,
    booking_id INTEGER, rating INTEGER NOT NULL, comment TEXT, sentiment REAL, routed_to TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, patient_id INTEGER NOT NULL,
    booking_id INTEGER NOT NULL, insurer TEXT NOT NULL, service TEXT NOT NULL, amount INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, title TEXT NOT NULL,
    assignee TEXT NOT NULL, priority TEXT NOT NULL DEFAULT 'normal', status TEXT NOT NULL DEFAULT 'open',
    created_by TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_settings (
    clinic_id TEXT NOT NULL, agent TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    require_approval INTEGER NOT NULL DEFAULT 0, template TEXT, timing TEXT,
    PRIMARY KEY (clinic_id, agent)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, clinic_id TEXT NOT NULL, type TEXT NOT NULL,
    payload TEXT NOT NULL, handled_by TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_slots_clinic_time ON slots(clinic_id, start_time);
CREATE INDEX IF NOT EXISTS idx_bookings_clinic ON bookings(clinic_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
"""

CLINICS = [
    {"id": "smile-dental", "name": "Smile Dental Care", "specialty": "Dental", "city": "Hyderabad",
     "owner_name": "Dr. Priya Rao", "owner_phone": "9000000001", "tone": "warm, reassuring and simple",
     "review_link": "https://g.page/r/smile-dental/review",
     "followup_rules": {"Root Canal": {"next_step": "crown fitting", "days": 14},
                        "Braces Consultation": {"next_step": "braces fitting", "days": 7},
                        "Check-up & Cleaning": {"next_step": "6-month clean", "days": 180}}},
    {"id": "glow-aesthetics", "name": "Glow Aesthetics Med Spa", "specialty": "Aesthetics", "city": "Hyderabad",
     "owner_name": "Dr. Sana Khan", "owner_phone": "9000000002", "tone": "elegant, friendly and confident",
     "review_link": "https://g.page/r/glow-aesthetics/review",
     "followup_rules": {"Botox": {"next_step": "2-week Botox review", "days": 14},
                        "Chemical Peel": {"next_step": "next peel session", "days": 28},
                        "Laser Hair Removal": {"next_step": "next laser session", "days": 42}}},
]
DOCTORS = {
    "smile-dental": [("Dr. Priya Rao", "General Dentist"), ("Dr. Arjun Mehta", "Orthodontist")],
    "glow-aesthetics": [("Dr. Sana Khan", "Dermatologist"), ("Dr. Rohan Verma", "Aesthetic Physician")],
}
# name, price (Rs), minutes, insurance covered
SERVICE_CATALOG = {
    "smile-dental": [("Check-up & Cleaning", 800, 30, 1), ("Teeth Whitening", 6500, 60, 0),
                     ("Root Canal", 4500, 60, 1), ("Braces Consultation", 500, 30, 0)],
    "glow-aesthetics": [("Botox", 7000, 30, 0), ("Chemical Peel", 3000, 45, 0),
                        ("Laser Hair Removal", 2500, 45, 0), ("HydraFacial", 4500, 45, 0)],
}
SERVICES = {cid: [s[0] for s in items] for cid, items in SERVICE_CATALOG.items()}
FIRST = ["Kiran", "Meena", "Ravi", "Lakshmi", "Arif", "Divya", "Suresh", "Pooja", "Harsha", "Fatima", "Naveen",
         "Sravani", "Grace", "Anil", "Deepa", "Imran", "Keerthi", "Manoj", "Nikhil", "Priyanka", "Rahul", "Sana",
         "Teja", "Uma", "Varun", "Yamini", "Zoya", "Abhishek", "Bhavana", "Chaitanya", "Esha", "Gautam", "Hema",
         "Ishaan", "Jyothi", "Kavya", "Lavanya", "Mohan", "Neha", "Omkar"]
LAST = ["Reddy", "Iyer", "Teja", "Nair", "Khan", "Sharma", "Babu", "Patel", "Vardhan", "Begum", "Kumar", "Goud",
        "Thomas", "Rao", "Menon", "Ali", "Shetty", "Varma", "Joshi", "Das"]
CHANNELS = ["whatsapp", "whatsapp", "whatsapp", "instagram", "sms", "email", "facebook"]
INSURERS = ["Star Health", "HDFC Ergo", None, None]
SLOT_TIMES = ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30", "12:00", "12:30",
              "14:00", "14:30", "15:00", "15:30", "16:00", "16:30", "17:00", "17:30"]

DEFAULT_TEMPLATES = {
    "speed_to_lead": "Hi {name}, thanks for reaching out to {clinic} about {interest}! Our next openings: {slots}. Which works for you?",
    "speed_to_lead_voice": "Hi {name}, this is the assistant at {clinic}, calling about your {interest} enquiry. I can book you {slots}. Which works for you?",
    "recalls": "Hi {name}, you're due for your {service} at {clinic}. {slots}?",
    "gap_filler": "Hi {name}, good news - a {service} slot just opened at {clinic}: {slots}. Would you like it?",
    "no_show": "Hi {name}, we missed you today at {clinic}. No worries - would {slots} work instead?",
    "reviews_request": "Hi {name}, thanks for visiting {clinic} today! How was your visit? Reply with a number from 1 to 5.",
    "reviews_public": "That's wonderful, {name}! Would you share a quick review? It really helps others find us: {link}",
    "reviews_private": "We're so sorry, {name}. {owner} has been told personally and will call you today to make it right.",
    "treatment": "Hi {name}, a reminder from {clinic}: your {next_step} is due around {due}. Reply BOOK and we'll find a time.",
}
DEFAULT_TIMING = {
    "front_desk": "24/7, replies instantly", "knowledge": "On demand", "speed_to_lead": "Instantly (under 60 seconds)",
    "recalls": "Daily at 09:00 · patients due within 7 days", "gap_filler": "Instantly on cancellation",
    "reviews": "2 hours after the visit", "treatment": "3 days before the next step is due",
    "claims": "When a covered visit is completed", "morning_brief": "Daily at 07:00", "clinic_ops": "On demand",
}
AGENT_NAMES = list(DEFAULT_TIMING)
# Human-in-the-loop: recall campaigns go to staff for approval before sending.
AGENTS_REQUIRING_APPROVAL_BY_DEFAULT = {"recalls"}


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def now_iso() -> str:
    return datetime.now().isoformat(timespec="minutes")


def init_db(reset: bool = False) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if reset and DB_PATH.exists():
        DB_PATH.unlink()
    conn = get_conn()
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT COUNT(*) FROM clinics").fetchone()[0]:
        _seed(conn)
        conn.commit()
    conn.close()


def _working_day(d: date) -> date:
    return d + timedelta(days=1) if d.weekday() == 6 else d


def _seed(conn: sqlite3.Connection) -> None:
    rng = random.Random(11)
    today = date.today()
    now = now_iso()
    for c in CLINICS:
        cid = c["id"]
        conn.execute("INSERT INTO clinics VALUES (?,?,?,?,?,?,?,?,?)",
                     (cid, c["name"], c["specialty"], c["city"], c["owner_name"], c["owner_phone"], c["tone"],
                      c["review_link"], json.dumps(c["followup_rules"])))
        for agent in AGENT_NAMES:
            conn.execute("INSERT INTO agent_settings (clinic_id, agent, enabled, require_approval, timing) VALUES (?,?,1,?,?)",
                         (cid, agent, int(agent in AGENTS_REQUIRING_APPROVAL_BY_DEFAULT), DEFAULT_TIMING[agent]))
        for name, price, minutes, covered in SERVICE_CATALOG[cid]:
            conn.execute("INSERT INTO services (clinic_id, name, price, minutes, insurance_covered) VALUES (?,?,?,?,?)",
                         (cid, name, price, minutes, covered))
        doctor_ids = [conn.execute("INSERT INTO doctors (clinic_id, name, specialty) VALUES (?,?,?)",
                                   (cid, n, s)).lastrowid for n, s in DOCTORS[cid]]
        slot_ids_by_day: dict[str, list[int]] = {}
        for day in range(0, 10):
            d = today + timedelta(days=day)
            if d.weekday() == 6:
                continue
            for doc in doctor_ids:
                for t in SLOT_TIMES:
                    sid = conn.execute("INSERT INTO slots (clinic_id, doctor_id, start_time) VALUES (?,?,?)",
                                       (cid, doc, f"{d.isoformat()}T{t}")).lastrowid
                    slot_ids_by_day.setdefault(d.isoformat(), []).append(sid)

        # 220 patients per clinic with realistic history; each has at most one upcoming booking.
        names = rng.sample([f"{f} {l}" for f in FIRST for l in LAST], 220)
        patient_ids = []
        for i, name in enumerate(names):
            last_visit = today - timedelta(days=rng.randint(30, 240))
            if i < 9:            # due now or overdue -> Recalls agent has work
                recall_due = today - timedelta(days=rng.randint(0, 20))
            elif i < 40:
                recall_due = today + timedelta(days=rng.randint(8, 30))      # due later this month
            else:
                recall_due = today + timedelta(days=rng.randint(31, 170))
            insurer = rng.choice(INSURERS) if cid == "smile-dental" else None
            patient_ids.append(conn.execute(
                "INSERT INTO patients (clinic_id, name, phone, preferred_channel, insurer, last_visit, recall_due, opted_out)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (cid, name, f"9{rng.randint(100000000, 999999999)}", CHANNELS[i % len(CHANNELS)], insurer,
                 last_visit.isoformat(), recall_due.isoformat(), int(i == 3))).lastrowid)

        # Bookings: busy today and next days (about 65%), quieter later. One booking per patient.
        bookable = iter(patient_ids[9:])
        tomorrow = _working_day(today + timedelta(days=1)).isoformat()
        demo_slot = conn.execute("SELECT id FROM slots WHERE clinic_id=? AND start_time=? AND doctor_id=?",
                                 (cid, f"{tomorrow}T14:30", doctor_ids[0])).fetchone()[0]
        _book(conn, cid, demo_slot, next(bookable), SERVICES[cid][0], now)   # the "can't make my 2:30 tomorrow" patient
        for day, ids in slot_ids_by_day.items():
            fill = 0.65 if day <= (today + timedelta(days=3)).isoformat() else 0.3
            for sid in ids:
                if sid == demo_slot or rng.random() > fill:
                    continue
                pid = next(bookable, None)
                if pid is None:
                    break
                _book(conn, cid, sid, pid, rng.choice(SERVICES[cid]), now)
        for pid in patient_ids[5:8]:
            conn.execute("INSERT INTO waitlist (clinic_id, patient_id, service, created_at) VALUES (?,?,?,?)",
                         (cid, pid, SERVICES[cid][0], now))


def _book(conn, cid, slot_id, patient_id, service, now):
    conn.execute("UPDATE slots SET is_booked=1 WHERE id=?", (slot_id,))
    conn.execute("INSERT INTO bookings (clinic_id, slot_id, patient_id, service, source, created_at) VALUES (?,?,?,?,?,?)",
                 (cid, slot_id, patient_id, service, "seed", now))
