import socket
import time
import threading
import requests
import json

# ==========================================
# LORA COMMUNICATION SIMULATION
# ==========================================
# In Phase 1, these HTTP requests will be replaced by Serial commands sent to ESP32:
# serial.write(f"AT+SEND={payload}".encode())

def send_message_http(node_ip, port, endpoint, data):
    """
    Simulates sending a LoRa packet by sending an HTTP POST request to the target node.
    """
    url = f"http://{node_ip}:{port}{endpoint}"
    try:
        # Short timeout to simulate LoRa dropping packets or node being offline
        response = requests.post(url, json=data, timeout=3.0)
        return response.status_code == 200
    except requests.exceptions.RequestException as e:
        print(f"[LoRa Sim] Failed to send message to {node_ip}:{port}: {e}")
        return False

# ==========================================
# REDUNDANCY (HEARTBEAT) MODULE
# ==========================================

class HeartbeatSender(threading.Thread):
    def __init__(self, backup_ip, backup_port=5005, interval=2):
        super().__init__(daemon=True)
        self.backup_ip = backup_ip
        self.backup_port = backup_port
        self.interval = interval
        self.active = True

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        print(f"[Heartbeat] Primary Server Active. Sending Heartbeats to {self.backup_ip}:{self.backup_port}...")
        while self.active:
            try:
                sock.sendto(b"HEARTBEAT_OK", (self.backup_ip, self.backup_port))
            except Exception as e:
                print(f"[Heartbeat] Error sending heartbeat: {e}")
            time.sleep(self.interval)

class HeartbeatListener(threading.Thread):
    def __init__(self, listen_port=5005, timeout_limit=3, timeout_secs=5.0, failover_callback=None):
        super().__init__(daemon=True)
        self.listen_port = listen_port
        self.timeout_limit = timeout_limit
        self.timeout_secs = timeout_secs
        self.failover_callback = failover_callback
        self.is_master = False

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(('0.0.0.0', self.listen_port))
        sock.settimeout(self.timeout_secs)
        print(f"[Heartbeat] Backup Server Listening on UDP {self.listen_port}...")
        
        missed_count = 0
        while not self.is_master:
            try:
                data, addr = sock.recvfrom(1024)
                if data == b"HEARTBEAT_OK":
                    if missed_count > 0:
                        print("[Heartbeat] Primary is Alive again. Resuming backup mode.")
                    missed_count = 0
            except socket.timeout:
                missed_count += 1
                print(f"[Heartbeat] Warning: Primary silent. Missed count: {missed_count}")
                if missed_count >= self.timeout_limit:
                    print("!!! FAILOVER DETECTED: Primary node is offline !!!")
                    self.is_master = True
                    if self.failover_callback:
                        self.failover_callback()
                    break
