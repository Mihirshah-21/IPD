import sqlite3
import datetime
import os

class DBManager:
    def __init__(self, db_name="node.db"):
        self.db_name = db_name
        self.init_db()

    def get_connection(self):
        """
        Opens a SQLite connection.
        - check_same_thread=False  : safe for Flask multi-thread + background threads
        - WAL journal mode          : Phase 1B — prevents data loss on crash
        """
        conn = sqlite3.connect(self.db_name, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")   # Phase 1B: Write-Ahead Log
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        conn = self.get_connection()
        cursor = conn.cursor()

        # Core patient table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS patients (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                name    TEXT    NOT NULL,
                ward    TEXT    NOT NULL,
                doctor  TEXT    NOT NULL
            )
        ''')

        # Status update table (each doctor broadcast creates one row)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS updates (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id  INTEGER NOT NULL,
                status      TEXT    NOT NULL,
                timestamp   TEXT    NOT NULL,
                signature   TEXT,
                submitted_by TEXT   DEFAULT 'Doctor',
                FOREIGN KEY(patient_id) REFERENCES patients(id)
            )
        ''')

        # Phase 1C: Delegation token table
        # Doctor generates a short-lived PIN before entering surgery
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS delegate_tokens (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                token       TEXT    NOT NULL UNIQUE,
                created_by  TEXT    NOT NULL,
                valid_until TEXT    NOT NULL,
                is_active   INTEGER DEFAULT 1
            )
        ''')

        # Phase 2: Users for Role-Based Auth
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                private_key_hex TEXT,
                public_key_hex TEXT,
                availability TEXT DEFAULT 'Available'
            )
        ''')

        conn.commit()

        # ── Schema migrations (safe to run on existing DBs) ──
        # Adds columns / tables introduced in Phase 1B/1C without wiping data.
        try:
            cursor.execute("ALTER TABLE updates ADD COLUMN submitted_by TEXT DEFAULT 'Doctor'")
            conn.commit()
            print(f"[DB] Migration: added 'submitted_by' column to updates table.")
        except Exception:
            pass  # Column already exists — no action needed

        try:
            cursor.execute("ALTER TABLE patients ADD COLUMN discharged INTEGER DEFAULT 0")
            conn.commit()
            print(f"[DB] Migration: added 'discharged' column to patients table.")
        except Exception:
            pass

        conn.close()

    # ─────────────────────────────────────────────
    # PATIENT METHODS
    # ─────────────────────────────────────────────

    def add_patient(self, name, ward, doctor, force_id=None):
        """
        Inserts a new patient.
        force_id: used by ward_node replication to preserve the original ID
                  from Node A so both databases stay in sync.
        """
        conn = self.get_connection()
        cursor = conn.cursor()
        if force_id:
            cursor.execute(
                'INSERT OR REPLACE INTO patients (id, name, ward, doctor) VALUES (?, ?, ?, ?)',
                (force_id, name, ward, doctor)
            )
            patient_id = force_id
        else:
            cursor.execute(
                'INSERT INTO patients (name, ward, doctor) VALUES (?, ?, ?)',
                (name, ward, doctor)
            )
            patient_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return patient_id

    def get_patients(self, include_discharged=False):
        conn = self.get_connection()
        cursor = conn.cursor()
        if include_discharged:
            cursor.execute('SELECT * FROM patients')
        else:
            cursor.execute('SELECT * FROM patients WHERE discharged = 0')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def get_patient_by_id(self, patient_id):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM patients WHERE id = ?', (patient_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    def discharge_patient(self, patient_id):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('UPDATE patients SET discharged = 1 WHERE id = ?', (patient_id,))
        conn.commit()
        conn.close()

    # ─────────────────────────────────────────────
    # USER METHODS (Phase 2)
    # ─────────────────────────────────────────────

    def add_user(self, username, password_hash, role, private_key_hex=None, public_key_hex=None):
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                'INSERT INTO users (username, password_hash, role, private_key_hex, public_key_hex) VALUES (?, ?, ?, ?, ?)',
                (username, password_hash, role, private_key_hex, public_key_hex)
            )
            conn.commit()
        except sqlite3.IntegrityError:
            pass # User already exists
        finally:
            conn.close()

    def get_user_by_username(self, username):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users WHERE username = ?', (username,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None
        
    def get_users(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def update_doctor_availability(self, username, status):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('UPDATE users SET availability = ? WHERE username = ? AND role = "Doctor"', (status, username))
        conn.commit()
        conn.close()

    def get_doctors_availability(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT username, availability FROM users WHERE role = "Doctor"')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    # ─────────────────────────────────────────────
    # STATUS UPDATE METHODS
    # ─────────────────────────────────────────────

    def add_update(self, patient_id, status, signature,
                   force_id=None, force_timestamp=None, submitted_by="Doctor"):
        """
        Records a status update.
        force_id / force_timestamp: used during replication so both nodes
                                    store identical records.
        submitted_by: "Doctor" normally, or "Delegate:<token>" for PIN submissions.
        """
        conn = self.get_connection()
        cursor = conn.cursor()
        timestamp = force_timestamp if force_timestamp else self._format_timestamp()

        if force_id:
            cursor.execute(
                '''INSERT OR REPLACE INTO updates
                   (id, patient_id, status, timestamp, signature, submitted_by)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (force_id, patient_id, status, timestamp, signature, submitted_by)
            )
            update_id = force_id
        else:
            cursor.execute(
                '''INSERT INTO updates
                   (patient_id, status, timestamp, signature, submitted_by)
                   VALUES (?, ?, ?, ?, ?)''',
                (patient_id, status, timestamp, signature, submitted_by)
            )
            update_id = cursor.lastrowid

        conn.commit()
        conn.close()

        # Return a dict so reception_node can easily forward it to ward_node
        return {
            "id":           update_id,
            "patient_id":   patient_id,
            "status":       status,
            "timestamp":    timestamp,
            "signature":    signature,
            "submitted_by": submitted_by
        }

    def get_latest_updates(self):
        """
        Returns one row per patient containing their latest status.
        Used by ward_display.html to build the live board.
        """
        conn = self.get_connection()
        cursor = conn.cursor()

        # Get all updates first
        query = '''
            SELECT p.id, p.name, p.ward, p.doctor,
                   COALESCE(u.status,       'Registered (No Updates)') as status,
                   COALESCE(u.timestamp,    'N/A')                     as timestamp,
                   COALESCE(u.submitted_by, 'N/A')                     as submitted_by
            FROM patients p
            LEFT JOIN updates u ON u.patient_id = p.id
            WHERE u.timestamp = (
                SELECT MAX(timestamp) FROM updates WHERE patient_id = p.id
            ) OR u.id IS NULL
            GROUP BY p.id
        '''
        cursor.execute(query)
        rows = cursor.fetchall()

        # Ensure every patient appears (even those with zero updates)
        patients = self.get_patients()
        results = []
        for p in patients:
            found = False
            for r in rows:
                if p['id'] == r['id']:
                    results.append(dict(r))
                    found = True
                    break
            if not found:
                p['status']       = "Registered (No Updates)"
                p['timestamp']    = "N/A"
                p['submitted_by'] = "N/A"
                results.append(p)

        conn.close()
        return results

    def get_all_updates(self):
        """
        Phase 1B: Returns every update row — used by the JSON snapshot thread
                  to export a full backup to disk.
        """
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM updates ORDER BY timestamp DESC')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    # ─────────────────────────────────────────────
    # PHASE 1C: DELEGATION TOKEN METHODS
    # ─────────────────────────────────────────────

    def add_delegate_token(self, token, created_by, valid_until):
        """Stores a new delegation PIN generated by the doctor."""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            'INSERT OR REPLACE INTO delegate_tokens (token, created_by, valid_until, is_active) VALUES (?, ?, ?, 1)',
            (token, created_by, valid_until)
        )
        conn.commit()
        conn.close()

    def validate_token(self, token):
        """
        Returns True if the token exists, is active, and has not expired.
        Uses DB timestamp comparison for accuracy.
        """
        conn = self.get_connection()
        cursor = conn.cursor()
        now = self._format_timestamp()
        cursor.execute(
            '''SELECT id FROM delegate_tokens
               WHERE token = ? AND is_active = 1 AND valid_until > ?''',
            (token, now)
        )
        row = cursor.fetchone()
        conn.close()
        return row is not None

    def revoke_token(self, token):
        """Lets the doctor manually revoke a PIN before it expires."""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE delegate_tokens SET is_active = 0 WHERE token = ?',
            (token,)
        )
        conn.commit()
        conn.close()

    def get_active_tokens(self):
        """Returns all currently valid delegation PINs — shown on reception dashboard."""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = self._format_timestamp()
        cursor.execute(
            '''SELECT token, created_by, valid_until FROM delegate_tokens
               WHERE is_active = 1 AND valid_until > ?
               ORDER BY valid_until ASC''',
            (now,)
        )
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    # ─────────────────────────────────────────────
    # HELPERS
    # ─────────────────────────────────────────────

    def _format_timestamp(self):
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
