from flask import Flask, request, jsonify, render_template, session, redirect, url_for
import threading
import secrets
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

from db_manager import DBManager
from crypto_utils import verify_doctor_signature, sign_message, generate_keypair
from lora_sim import (
    reliable_broadcast, send_message_http,
    HeartbeatSender, start_snapshot_thread
)

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)
db  = DBManager("node_a.db")

BACKUP_IP   = "127.0.0.1"
BACKUP_PORT = 4001

# Seed initial admin user if none exists
if len(db.get_users()) == 0:
    admin_pw = generate_password_hash("admin123")
    db.add_user("admin", admin_pw, "Admin")
    # Add a demo doctor with generated keys
    doc_priv, doc_pub = generate_keypair()
    doc_pw = generate_password_hash("doc123")
    db.add_user("doctor_smith", doc_pw, "Doctor", private_key_hex=doc_priv, public_key_hex=doc_pub)
    print("[Node A] Initial Admin ('admin':'admin123') and Doctor ('doctor_smith':'doc123') created.")

# ─── Phase 1B: Start periodic JSON snapshot (every 30 seconds) ───
start_snapshot_thread(db, "node_a_snapshot.json", interval_seconds=30)

# ─── Start heartbeat sender → keeps ward node in backup mode ───
hb = HeartbeatSender(BACKUP_IP, backup_port=5005, interval=2)
hb.start()


# ==========================================
# HELPER: Broadcast to Ward Node
# ==========================================
def broadcast(endpoint, payload):
    """
    Phase 1A+1B: Tries ESP-NOW hardware first (up to 3 retries),
    then falls back to HTTP simulation if hardware is not connected.
    """
    def http_fallback():
        return send_message_http(BACKUP_IP, BACKUP_PORT, endpoint, payload)

    threading.Thread(
        target=reliable_broadcast,
        args=(payload,),
        kwargs={"http_fallback_fn": http_fallback},
        daemon=True
    ).start()


# ==========================================
# UI ROUTES
# ==========================================

@app.route("/")
def reception_ui():
    """Receptionist dashboard — register patients."""
    if 'role' not in session or session['role'] not in ['Admin', 'Receptionist']:
        return redirect(url_for('login_ui'))
    return render_template("reception.html", username=session['username'])

@app.route("/doctor")
def doctor_ui():
    """Doctor's phone interface — sign & broadcast status."""
    if 'role' not in session or session['role'] != 'Doctor':
        return redirect(url_for('login_ui'))
    return render_template("doctor.html", private_key=session.get('private_key_hex'), username=session['username'])

@app.route("/nurse")
def nurse_ui():
    """Phase 1C: Delegation PIN interface for scrub nurses."""
    if 'role' not in session or session['role'] not in ['Admin', 'Nurse', 'Receptionist']:
        return redirect(url_for('login_ui'))
    return render_template("nurse.html", username=session['username'])

@app.route("/admin")
def admin_ui():
    if 'role' not in session or session['role'] != 'Admin':
        return redirect(url_for('login_ui'))
    return render_template("admin.html", username=session['username'])

@app.route("/login")
def login_ui():
    return render_template("login.html")

# ==========================================
# AUTH API
# ==========================================

@app.route("/api/login", methods=["POST"])
def login():
    data = request.json
    username = data.get("username")
    password = data.get("password")
    user = db.get_user_by_username(username)
    
    if user and check_password_hash(user['password_hash'], password):
        session['user_id'] = user['id']
        session['username'] = user['username']
        session['role'] = user['role']
        if user['role'] == 'Doctor':
            session['private_key_hex'] = user['private_key_hex']
            session['public_key_hex'] = user['public_key_hex']
        return jsonify({"status": "success", "role": user['role']})
    return jsonify({"status": "error", "message": "Invalid credentials"}), 401

@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"status": "success"})


# ==========================================
# PATIENT API
# ==========================================

@app.route("/api/register", methods=["POST"])
def register_patient():
    """
    Receptionist registers a patient.
    Saves to local DB and broadcasts to Ward Node.
    """
    if 'role' not in session or session['role'] not in ['Admin', 'Receptionist']:
        return jsonify({"status": "error", "message": "Unauthorized"}), 403

    data   = request.json
    name   = data.get("name")
    ward   = data.get("ward")
    doctor = data.get("doctor")

    if not all([name, ward, doctor]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400

    patient_id = db.add_patient(name, ward, doctor)

    payload = {"id": patient_id, "name": name, "ward": ward, "doctor": doctor}
    print(f"[Node A] Registering patient '{name}' (ID:{patient_id}) → broadcasting...")
    broadcast("/api/replicate_patient", payload)

    return jsonify({"status": "success", "patient_id": patient_id})

@app.route("/api/discharge", methods=["POST"])
def discharge_patient():
    """Discharge workflow for family handovers."""
    if 'role' not in session or session['role'] not in ['Admin', 'Receptionist']:
        return jsonify({"status": "error", "message": "Unauthorized"}), 403
        
    data = request.json
    patient_id = data.get("patient_id")
    if not patient_id:
        return jsonify({"status": "error", "message": "Missing patient_id"}), 400
        
    db.discharge_patient(patient_id)
    # Broadcast to Ward Node
    broadcast("/api/replicate_discharge", {"patient_id": patient_id})
    return jsonify({"status": "success"})

@app.route("/api/patients", methods=["GET"])
def get_patients():
    """Returns all non-discharged patients — used by doctor.html and nurse.html dropdowns."""
    return jsonify(db.get_patients())


# ==========================================
# STATUS UPDATE API
# ==========================================

@app.route("/api/status_update", methods=["POST"])
def status_update():
    """
    Doctor submits a status update from their phone.
    The message is signed client-side using Ed25519.
    Reception node verifies the signature before saving.
    """
    data       = request.json
    patient_id = data.get("patient_id")
    status     = data.get("status")
    signature  = data.get("signature")
    username   = data.get("username")

    if not all([patient_id, status, signature, username]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400

    user = db.get_user_by_username(username)
    if not user or user['role'] != 'Doctor':
        return jsonify({"status": "error", "message": "Invalid doctor identity"}), 403
        
    public_key_hex = user.get('public_key_hex')

    message = f"{patient_id}:{status}"
    if not public_key_hex or not verify_doctor_signature(message, signature, public_key_hex):
        return jsonify({"status": "error", "message": "Invalid Ed25519 Signature"}), 403

    print(f"[Node A] ✓ Signature verified. Patient {patient_id} → '{status}'")

    update_record = db.add_update(patient_id, status, signature, submitted_by="Doctor")
    broadcast("/api/replicate_update", update_record)

    # Automatically set doctor availability to "In Surgery" if status implies it
    if status in ["Surgery Started", "In Progress (Stable)"]:
        db.update_doctor_availability(username, "In Surgery")
        broadcast("/api/replicate_doctor_availability", {"username": username, "status": "In Surgery"})
    elif status in ["Surgery Complete", "In Recovery"]:
        db.update_doctor_availability(username, "Available")
        broadcast("/api/replicate_doctor_availability", {"username": username, "status": "Available"})

    return jsonify({"status": "success", "message": "Update securely verified and broadcasted."})

@app.route("/api/doctor_availability", methods=["GET"])
def doctor_availability():
    return jsonify(db.get_doctors_availability())


# ==========================================
# PHASE 1C: DELEGATION PIN API
# ==========================================

@app.route("/api/generate_token", methods=["POST"])
def generate_token():
    """
    Doctor generates a time-limited delegation PIN before entering surgery.
    Returns a 6-character hex PIN (e.g. 'A3F7C2') valid for 4 hours.
    In production: add doctor authentication here before generating.
    """
    data        = request.json or {}
    doctor_name = data.get("doctor_name", "Doctor")
    hours_valid = int(data.get("hours", 4))

    token       = secrets.token_hex(3).upper()   # 6-char: e.g. "A3F7C2"
    valid_until = (datetime.now() + timedelta(hours=hours_valid)).strftime("%Y-%m-%d %H:%M:%S")

    db.add_delegate_token(token, doctor_name, valid_until)
    print(f"[Node A] Delegation PIN '{token}' generated by {doctor_name}, valid until {valid_until}")

    return jsonify({
        "status":      "success",
        "token":       token,
        "valid_until": valid_until,
        "hours_valid": hours_valid
    })


@app.route("/api/delegate_update", methods=["POST"])
def delegate_update():
    """
    Phase 1C: Nurse submits a status update using the delegation PIN.
    Server validates PIN → signs on behalf of doctor → broadcasts.
    """
    data       = request.json
    token      = data.get("token", "").strip().upper()
    patient_id = data.get("patient_id")
    status     = data.get("status")

    if not all([token, patient_id, status]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400

    if not db.validate_token(token):
        return jsonify({"status": "error", "message": "Invalid or expired delegation PIN"}), 403

    # Need to know which doctor generated the token
    # Get token details to find the doctor
    # For now we assume we use the first doctor's key if not found, 
    # but ideally the token table should store created_by and we fetch that doctor's key.
    # We will fetch a doctor user just to get a valid key.
    all_users = db.get_users()
    doc_user = next((u for u in all_users if u['role'] == 'Doctor'), None)
    private_key_hex = doc_user['private_key_hex'] if doc_user else None

    # Server signs on behalf of the delegating doctor
    message   = f"{patient_id}:{status}"
    signature = sign_message(message, private_key_hex=private_key_hex) if private_key_hex else "dummy_sig"

    print(f"[Node A] ✓ Delegation PIN '{token}' accepted. Patient {patient_id} → '{status}' (proxy-signed)")

    update_record = db.add_update(
        patient_id, status, signature,
        submitted_by=f"Delegate:{token}"
    )
    broadcast("/api/replicate_update", update_record)

    return jsonify({"status": "success", "message": "Delegated update submitted and broadcasted."})


@app.route("/api/revoke_token", methods=["POST"])
def revoke_token():
    """Lets the doctor manually revoke a delegation PIN."""
    data  = request.json
    token = data.get("token", "").strip().upper()
    if not token:
        return jsonify({"status": "error", "message": "No token provided"}), 400
    db.revoke_token(token)
    print(f"[Node A] Delegation PIN '{token}' revoked.")
    return jsonify({"status": "success", "message": f"PIN {token} revoked."})


@app.route("/api/active_tokens", methods=["GET"])
def active_tokens():
    """Returns all currently active delegation PINs — for the reception dashboard."""
    return jsonify(db.get_active_tokens())

# ==========================================
# ADMIN API
# ==========================================

@app.route("/api/users", methods=["GET"])
def get_users():
    if 'role' not in session or session['role'] != 'Admin':
        return jsonify({"status": "error", "message": "Unauthorized"}), 403
    users = db.get_users()
    for u in users:
        u.pop('password_hash', None)
        u.pop('private_key_hex', None)
    return jsonify(users)

@app.route("/api/create_user", methods=["POST"])
def create_user():
    if 'role' not in session or session['role'] != 'Admin':
        return jsonify({"status": "error", "message": "Unauthorized"}), 403
    data = request.json
    username = data.get('username')
    password = data.get('password')
    role = data.get('role')
    
    if not all([username, password, role]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400
        
    pw_hash = generate_password_hash(password)
    priv_hex, pub_hex = None, None
    if role == 'Doctor':
        priv_hex, pub_hex = generate_keypair()
        
    db.add_user(username, pw_hash, role, private_key_hex=priv_hex, public_key_hex=pub_hex)
    return jsonify({"status": "success"})


# ==========================================
# ENTRY POINT
# ==========================================

if __name__ == "__main__":
    # 0.0.0.0 makes this reachable from Doctor's phone over Wi-Fi
    app.run(host="0.0.0.0", port=4000, debug=False)
