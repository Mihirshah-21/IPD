from flask import Flask, request, jsonify, render_template
import threading
import time

from db_manager import DBManager
from crypto_utils import verify_doctor_signature
from lora_sim import send_message_http, HeartbeatSender

app = Flask(__name__)
db = DBManager("node_a.db")

BACKUP_IP = "127.0.0.1"
BACKUP_PORT = 4001

# Start the Heartbeat
hb = HeartbeatSender(BACKUP_IP, backup_port=5005, interval=2)
hb.start()

@app.route("/")
def reception_ui():
    """Renders the Receptionist Dashboard"""
    return render_template("reception.html")

@app.route("/doctor")
def doctor_ui():
    """Renders the Doctor Mobile Interface"""
    return render_template("doctor.html")

@app.route("/api/register", methods=["POST"])
def register_patient():
    data = request.json
    name = data.get("name")
    ward = data.get("ward")
    doctor = data.get("doctor")
    
    if not all([name, ward, doctor]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400
        
    # Save locally
    patient_id = db.add_patient(name, ward, doctor)
    
    # Simulating LoRa broadcast to Ward Display Node (Node B)
    payload = {
        "id": patient_id,
        "name": name, 
        "ward": ward, 
        "doctor": doctor
    }
    
    print(f"[Node A] Broadcasting new patient {name} via LoRa Sim...")
    # Fire and forget replication
    threading.Thread(target=send_message_http, args=(BACKUP_IP, BACKUP_PORT, "/api/replicate_patient", payload)).start()

    return jsonify({"status": "success", "patient_id": patient_id})

@app.route("/api/patients", methods=["GET"])
def get_patients():
    return jsonify(db.get_patients())

@app.route("/api/status_update", methods=["POST"])
def status_update():
    """Receives update from Doctor UI, verifies signature, saves, and broadcasts."""
    data = request.json
    patient_id = data.get("patient_id")
    status = data.get("status")
    signature = data.get("signature")
    
    if not all([patient_id, status, signature]):
        return jsonify({"status": "error", "message": "Missing fields"}), 400
        
    # SECURITY: Verify Ed25519 Signature
    message = f"{patient_id}:{status}"
    if not verify_doctor_signature(message, signature):
        return jsonify({"status": "error", "message": "Invalid Signature"}), 403
        
    print(f"[Node A] Signature verified for Patient {patient_id}. Logging and broadcasting.")
    
    # Save locally
    update_record = db.add_update(patient_id, status, signature)
    
    # Broadcast to Ward Display
    threading.Thread(target=send_message_http, args=(BACKUP_IP, BACKUP_PORT, "/api/replicate_update", update_record)).start()
    
    return jsonify({"status": "success", "message": "Update securely verified and broadcasted."})


if __name__ == "__main__":
    # Must bind to 0.0.0.0 to allow Doctor phone to connect over Wi-Fi
    app.run(host="0.0.0.0", port=4000)
