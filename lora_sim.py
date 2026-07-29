import socket
import time
import threading
import json
import queue
import requests

# ==========================================
# PHASE 1A: ESP32 SERIAL HARDWARE BRIDGE
# ==========================================
# Set this to the USB port your ESP32 is plugged into.
#   macOS:   /dev/cu.usbserial-XXXX  or  /dev/cu.SLAB_USBtoUART
#   Windows: COM3, COM4, etc.
ESP32_PORT = "/dev/cu.usbserial-10"
BAUD_RATE  = 115200

_esp32_serial = None
_serial_lock  = threading.Lock()

def _get_serial():
    """Lazy-initializes and returns the serial connection to the ESP32."""
    global _esp32_serial
    with _serial_lock:
        if _esp32_serial is None or not _esp32_serial.is_open:
            try:
                import serial
                _esp32_serial = serial.Serial(ESP32_PORT, BAUD_RATE, timeout=1)
                time.sleep(2)   # Wait for ESP32 reset after USB connect
                print(f"[ESP-NOW] Connected to ESP32 on {ESP32_PORT}")
            except Exception as e:
                print(f"[ESP-NOW] Port unavailable ({e}). HTTP fallback will be used.")
                _esp32_serial = None
    return _esp32_serial


def send_message_hardware(payload_dict):
    """
    Phase 1A: Sends a JSON payload over USB Serial to the ESP32,
    which broadcasts it wirelessly via ESP-NOW to the ward-side ESP32.
    Returns True on success, False if ESP32 is unavailable.
    """
    ser = _get_serial()
    if ser and ser.is_open:
        try:
            line = json.dumps(payload_dict) + "\n"
            ser.write(line.encode('utf-8'))
            return True
        except Exception as e:
            print(f"[ESP-NOW] Serial write failed: {e}")
    return False


# ==========================================
# PHASE 1B: RELIABLE BROADCAST WITH RETRY QUEUE
# ==========================================
_retry_queue = queue.Queue()

def reliable_broadcast(payload_dict, http_fallback_fn=None):
    """
    Phase 1B: Tries hardware first. On failure, retries up to 3 times
    with a 1-second gap. If all hardware attempts fail, uses HTTP fallback.
    Any persistent failure is logged to the retry queue for manual inspection.
    """
    for attempt in range(1, 4):
        if send_message_hardware(payload_dict):
            return True
        print(f"[Broadcast] Hardware attempt {attempt}/3 failed. Retrying...")
        time.sleep(1)

    # All hardware attempts failed → HTTP fallback
    if http_fallback_fn:
        print("[Broadcast] All hardware attempts failed. Using HTTP fallback.")
        return http_fallback_fn()

    # Both hardware and fallback failed → log to retry queue
    _retry_queue.put(payload_dict)
    print(f"[Broadcast] Added to retry queue. Queue depth: {_retry_queue.qsize()}")
    return False


def get_retry_queue_depth():
    """Returns how many messages are stuck in the retry queue."""
    return _retry_queue.qsize()


# ==========================================
# LEGACY HTTP SIMULATION (Phase 0 fallback)
# ==========================================
def send_message_http(node_ip, port, endpoint, data):
    """
    Simulates a LoRa packet using an HTTP POST.
    Still used as the fallback when ESP32 is not connected.
    """
    url = f"http://{node_ip}:{port}{endpoint}"
    try:
        response = requests.post(url, json=data, timeout=3.0)
        return response.status_code == 200
    except requests.exceptions.RequestException as e:
        print(f"[LoRa Sim] HTTP fallback failed to {node_ip}:{port}: {e}")
        return False


# ==========================================
# PHASE 1B: PERIODIC JSON SNAPSHOT THREAD
# ==========================================
def start_snapshot_thread(db, snapshot_path, interval_seconds=30):
    """
    Phase 1B: Exports the entire database to a JSON file every N seconds.
    This is the human-readable recovery file if SQLite gets corrupted.
    Run this as a daemon thread from both reception_node and ward_node.
    """
    def _snapshot_loop():
        print(f"[Snapshot] Auto-backup started → {snapshot_path} (every {interval_seconds}s)")
        while True:
            time.sleep(interval_seconds)
            try:
                data = {
                    "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "patients":    db.get_patients(),
                    "updates":     db.get_all_updates()
                }
                with open(snapshot_path, 'w') as f:
                    json.dump(data, f, indent=2)
                print(f"[Snapshot] Saved {len(data['patients'])} patients, "
                      f"{len(data['updates'])} updates → {snapshot_path}")
            except Exception as e:
                print(f"[Snapshot] Export failed: {e}")

    t = threading.Thread(target=_snapshot_loop, daemon=True)
    t.start()
    return t


# ==========================================
# REDUNDANCY: HEARTBEAT MODULE
# ==========================================

class HeartbeatSender(threading.Thread):
    """
    Daemon thread running on Node A.
    Broadcasts a UDP heartbeat every `interval` seconds to the backup node.
    If this stops, HeartbeatListener on Node B triggers failover.
    """
    def __init__(self, backup_ip, backup_port=5005, interval=2):
        super().__init__(daemon=True)
        self.backup_ip   = backup_ip
        self.backup_port = backup_port
        self.interval    = interval
        self.active      = True

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        print(f"[Heartbeat] Sender active → pinging {self.backup_ip}:{self.backup_port} every {self.interval}s")
        while self.active:
            try:
                sock.sendto(b"HEARTBEAT_OK", (self.backup_ip, self.backup_port))
            except Exception as e:
                print(f"[Heartbeat] Send error: {e}")
            time.sleep(self.interval)


class HeartbeatListener(threading.Thread):
    """
    Daemon thread running on Node B.
    Listens for UDP heartbeats from Node A.
    If `timeout_limit` consecutive beats are missed, triggers failover_callback().
    """
    def __init__(self, listen_port=5005, timeout_limit=3,
                 timeout_secs=5.0, failover_callback=None):
        super().__init__(daemon=True)
        self.listen_port      = listen_port
        self.timeout_limit    = timeout_limit
        self.timeout_secs     = timeout_secs
        self.failover_callback = failover_callback
        self.is_master        = False

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(('0.0.0.0', self.listen_port))
        sock.settimeout(self.timeout_secs)
        print(f"[Heartbeat] Listener active on UDP :{self.listen_port} "
              f"(failover after {self.timeout_limit} missed beats)")

        missed_count = 0
        while not self.is_master:
            try:
                data, addr = sock.recvfrom(1024)
                if data == b"HEARTBEAT_OK":
                    if missed_count > 0:
                        print("[Heartbeat] Primary is alive again. Resuming backup mode.")
                    missed_count = 0
            except socket.timeout:
                missed_count += 1
                print(f"[Heartbeat] Warning — primary silent. Missed count: {missed_count}/{self.timeout_limit}")
                if missed_count >= self.timeout_limit:
                    print("!!! FAILOVER DETECTED: Primary node is offline. Node B promoting to master !!!")
                    self.is_master = True
                    if self.failover_callback:
                        self.failover_callback()
                    break
