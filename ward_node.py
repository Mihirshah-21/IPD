from flask import Flask, request, jsonify, render_template
import threading
import json

from db_manager import DBManager
from lora_sim import HeartbeatListener, start_snapshot_thread

app = Flask(__name__)
db  = DBManager("node_b.db")

IS_MASTER = False

# ─── Phase 1B: Start periodic JSON snapshot (every 30 seconds) ───
start_snapshot_thread(db, "node_b_snapshot.json", interval_seconds=30)


# ==========================================
# FAILOVER LOGIC
# ==========================================

def emergency_failover():
    global IS_MASTER
    IS_MASTER = True
    print("[Ward Node] ⚡ FAILOVER ACTIVATED — Node B is now MASTER.")

# Start heartbeat listener — triggers failover if Node A goes silent
hl = HeartbeatListener(
    listen_port=5005,
    timeout_limit=3,
    timeout_secs=5.0,
    failover_callback=emergency_failover
)
hl.start()


# ==========================================
# PHASE 1A: ESP32 SERIAL LISTENER THREAD
# ==========================================
ESP32_PORT = "/dev/cu.usbserial-10"   # ← Laptop B's ESP32 port
BAUD_RATE  = 115200


def handle_incoming_esp_packet(data: dict):
    """
    Routes an incoming ESP-NOW packet (decoded from JSON) to the correct DB operation.
    Mirrors what the HTTP replication routes do, but for wireless hardware transport.
    """
    if 'name' in data and 'ward' in data:
        # Patient registration replicated from Node A
        db.add_patient(data['name'], data['ward'], data['doctor'], force_id=data.get('id'))
        print(f"[ESP-NOW] ✓ Patient replicated: {data['name']}")

    elif 'status' in data and 'patient_id' in data:
        # Status update replicated from Node A
        db.add_update(
            data['patient_id'],
            data['status'],
            data.get('signature', ''),
            force_id=data.get('id'),
            force_timestamp=data.get('timestamp'),
            submitted_by=data.get('submitted_by', 'Unknown')
        )
        print(f"[ESP-NOW] ✓ Update replicated: Patient {data['patient_id']} → '{data['status']}'")
    elif 'patient_id' in data and len(data) == 1:
        # Discharge replicated from Node A
        db.discharge_patient(data['patient_id'])
        print(f"[ESP-NOW] ✓ Discharge replicated: Patient {data['patient_id']}")
    elif 'username' in data and 'status' in data and 'patient_id' not in data:
        # Doctor availability replicated
        db.update_doctor_availability(data['username'], data['status'])
        print(f"[ESP-NOW] ✓ Doctor availability replicated: {data['username']} -> {data['status']}")
    else:
        print(f"[ESP-NOW] Unknown packet type: {data}")


def listen_to_esp32():
    """
    Phase 1A: Background thread that reads incoming ESP-NOW packets from
    the ward-side ESP32 connected via USB serial.
    Gracefully falls back (prints warning) if no ESP32 is connected.
    """
    try:
        import serial
        ser = serial.Serial(ESP32_PORT, BAUD_RATE, timeout=1)
        print(f"[ESP-NOW Listener] Listening on {ESP32_PORT} at {BAUD_RATE} baud")
        while True:
            if ser.in_waiting > 0:
                raw = ser.readline().decode('utf-8', errors='ignore').strip()
                if raw and raw.startswith('{'):
                    try:
                        handle_incoming_esp_packet(json.loads(raw))
                    except json.JSONDecodeError:
                        print(f"[ESP-NOW] Malformed JSON ignored: {raw}")
    except ImportError:
        print("[ESP-NOW Listener] pyserial not installed — run: pip install pyserial")
    except Exception as e:
        print(f"[ESP-NOW Listener] Cannot open {ESP32_PORT}: {e}")
        print("[ESP-NOW Listener] Running in HTTP-only replication mode.")

threading.Thread(target=listen_to_esp32, daemon=True).start()


# ==========================================
# UI ROUTES
# ==========================================

@app.route("/")
def ward_display():
    """Full-screen live surgical status board."""
    return render_template("ward_display.html")


# ==========================================
# WARD STATUS API
# ==========================================

@app.route("/api/system_status", methods=["GET"])
def system_status():
    """Returns master/backup mode for the failover badge on ward display."""
    return jsonify({"is_master": IS_MASTER})


@app.route("/api/latest_updates", methods=["GET"])
def latest_updates():
    """Returns one row per patient with their most recent status."""
    return jsonify(db.get_latest_updates())


# ==========================================
# HTTP REPLICATION ROUTES (Phase 0 / Fallback)
# ==========================================
# These routes are still active and used when:
#   a) ESP32 hardware is not connected (Phase 0 simulation mode)
#   b) As a guaranteed fallback if an ESP-NOW packet is lost

@app.route("/api/replicate_patient", methods=["POST"])
def replicate_patient():
    """Receives a new patient registration from Node A via HTTP."""
    data = request.json
    print(f"[Node B] HTTP replication — patient: {data.get('name')}")
    db.add_patient(data['name'], data['ward'], data['doctor'], force_id=data['id'])
    return jsonify({"status": "synced"})


@app.route("/api/replicate_update", methods=["POST"])
def replicate_update():
    """Receives a status update from Node A via HTTP."""
    data = request.json
    print(f"[Node B] HTTP replication — update: Patient {data.get('patient_id')} → '{data.get('status')}'")
    db.add_update(
        data['patient_id'],
        data['status'],
        data.get('signature', ''),
        force_id=data.get('id'),
        force_timestamp=data.get('timestamp'),
        submitted_by=data.get('submitted_by', 'Unknown')
    )
    return jsonify({"status": "synced"})

@app.route("/api/replicate_discharge", methods=["POST"])
def replicate_discharge():
    """Receives a discharge from Node A via HTTP."""
    data = request.json
    patient_id = data.get('patient_id')
    print(f"[Node B] HTTP replication — discharge: Patient {patient_id}")
    db.discharge_patient(patient_id)
    return jsonify({"status": "synced"})

@app.route("/api/replicate_doctor_availability", methods=["POST"])
def replicate_doctor_availability():
    data = request.json
    db.update_doctor_availability(data['username'], data['status'])
    return jsonify({"status": "synced"})

@app.route("/api/doctor_availability", methods=["GET"])
def doctor_availability():
    return jsonify(db.get_doctors_availability())


# ==========================================
# ENTRY POINT
# ==========================================

if __name__ == "__main__":
    # Runs on port 4001 — can run on a separate laptop for full hardware demo
    app.run(host="0.0.0.0", port=4001, debug=False)
