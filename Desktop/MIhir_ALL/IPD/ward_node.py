from flask import Flask, request, jsonify, render_template
import threading

from db_manager import DBManager
from lora_sim import HeartbeatListener

app = Flask(__name__)
db = DBManager("node_b.db")

IS_MASTER = False

def emergency_failover():
    global IS_MASTER
    IS_MASTER = True
    print("[Ward Node] FAILOVER ACTIVATED. Taking command capabilities if necessary.")

# Start the Heartbeat listener
hl = HeartbeatListener(listen_port=5005, timeout_limit=3, failover_callback=emergency_failover)
hl.start()

@app.route("/")
def ward_display():
    """Renders the Ward Display Dashboard"""
    return render_template("ward_display.html")

@app.route("/api/system_status", methods=["GET"])
def system_status():
    return jsonify({"is_master": IS_MASTER})

@app.route("/api/latest_updates", methods=["GET"])
def latest_updates():
    return jsonify(db.get_latest_updates())

@app.route("/api/replicate_patient", methods=["POST"])
def replicate_patient():
    data = request.json
    print(f"[Node B] Receiving replicated patient data: {data['name']}")
    db.add_patient(data['name'], data['ward'], data['doctor'], force_id=data['id'])
    return jsonify({"status": "synced"})

@app.route("/api/replicate_update", methods=["POST"])
def replicate_update():
    data = request.json
    print(f"[Node B] Receiving replicated status update: Patient {data['patient_id']} -> {data['status']}")
    db.add_update(
        data['patient_id'], 
        data['status'], 
        data['signature'], 
        force_id=data['id'], 
        force_timestamp=data['timestamp']
    )
    return jsonify({"status": "synced"})

if __name__ == "__main__":
    # Runs on 4001 so it can be tested alongside reception_node.py locally
    app.run(host="0.0.0.0", port=4001)
