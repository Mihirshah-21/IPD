import sqlite3
import datetime
import os

class DBManager:
    def __init__(self, db_name="node.db"):
        self.db_name = db_name
        self.init_db()

    def get_connection(self):
        # sqlite3 needs check_same_thread=False if shared across threads (e.g. heartbeat receiver)
        conn = sqlite3.connect(self.db_name, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                ward TEXT NOT NULL,
                doctor TEXT NOT NULL
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS updates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                signature TEXT,
                FOREIGN KEY(patient_id) REFERENCES patients(id)
            )
        ''')
        conn.commit()
        conn.close()

    def _format_timestamp(self):
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def add_patient(self, name, ward, doctor, force_id=None):
        conn = self.get_connection()
        cursor = conn.cursor()
        if force_id:
             cursor.execute('INSERT OR REPLACE INTO patients (id, name, ward, doctor) VALUES (?, ?, ?, ?)', 
                            (force_id, name, ward, doctor))
             patient_id = force_id
        else:
            cursor.execute('INSERT INTO patients (name, ward, doctor) VALUES (?, ?, ?)', (name, ward, doctor))
            patient_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return patient_id

    def add_update(self, patient_id, status, signature, force_id=None, force_timestamp=None):
        conn = self.get_connection()
        cursor = conn.cursor()
        timestamp = force_timestamp if force_timestamp else self._format_timestamp()
        
        if force_id:
             cursor.execute('INSERT OR REPLACE INTO updates (id, patient_id, status, timestamp, signature) VALUES (?, ?, ?, ?, ?)', 
                            (force_id, patient_id, status, timestamp, signature))
             update_id = force_id
        else:
            cursor.execute('INSERT INTO updates (patient_id, status, timestamp, signature) VALUES (?, ?, ?, ?)', 
                           (patient_id, status, timestamp, signature))
            update_id = cursor.lastrowid
            
        conn.commit()
        conn.close()
        # Return dict of the inserted record to ease replication
        return {
            "id": update_id,
            "patient_id": patient_id,
            "status": status,
            "timestamp": timestamp,
            "signature": signature
        }

    def get_patients(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM patients')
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

    def get_latest_updates(self):
        # Gets the latest update for each patient
        conn = self.get_connection()
        cursor = conn.cursor()
        query = '''
            SELECT p.id, p.name, p.ward, p.doctor, 
                   COALESCE(u.status, 'Registered (No Updates)') as status, 
                   COALESCE(u.timestamp, 'N/A') as timestamp 
            FROM patients p
            LEFT JOIN updates u ON u.patient_id = p.id
            WHERE u.timestamp = (
                SELECT MAX(timestamp) FROM updates WHERE patient_id = p.id
            ) OR u.id IS NULL
            GROUP BY p.id
        '''
        cursor.execute(query)
        rows = cursor.fetchall()
        
        # for patients with no updates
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
                p['status'] = "Registered (No Updates)"
                p['timestamp'] = "N/A"
                results.append(p)
                
        conn.close()
        return results
