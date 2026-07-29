// ================================================================
// esp32_bridge.ino — USB ↔ ESP-NOW Bidirectional Bridge
// ================================================================
// Flash this firmware onto BOTH ESP32 boards via Arduino IDE.
//
// SETUP STEPS:
//   1. Flash a MAC-discovery sketch on each board first (see below).
//   2. Note each board's MAC address.
//   3. For ESP32 #1 (Laptop A side): set peerMac = MAC of ESP32 #2
//   4. For ESP32 #2 (Laptop B side): set peerMac = MAC of ESP32 #1
//   5. Flash this firmware on both boards with the correct peerMac.
//
// MAC DISCOVERY SKETCH (run once per board):
//   #include <WiFi.h>
//   void setup() { Serial.begin(115200); WiFi.mode(WIFI_STA); Serial.println(WiFi.macAddress()); }
//   void loop() {}
//
// HOW IT WORKS:
//   Python → USB Serial (JSON line) → ESP32 → ESP-NOW wireless → ESP32 → USB Serial → Python
// ================================================================

#include <esp_now.h>
#include <WiFi.h>

// ── IMPORTANT: Replace with the MAC address of the OTHER ESP32 ──
// Example: If this is ESP32 #1, set this to ESP32 #2's MAC address.
uint8_t peerMac[] = {0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF};

esp_now_peer_info_t peerInfo;

// ── Max ESP-NOW payload size is 250 bytes ──
#define MAX_PAYLOAD 240

// ─────────────────────────────────────────────────────────────────
// CALLBACK: Data received wirelessly → forward to Python via Serial
// ─────────────────────────────────────────────────────────────────
void onDataReceived(const uint8_t *mac, const uint8_t *data, int len) {
    // Write the raw bytes as a string, then newline so Python's readline() works
    Serial.write(data, len);
    Serial.println();    // Terminate line for Python readline()
}

// ─────────────────────────────────────────────────────────────────
// CALLBACK: Confirmation after sending (useful for debug)
// ─────────────────────────────────────────────────────────────────
void onDataSent(const uint8_t *mac_addr, esp_now_send_status_t status) {
    // Uncomment to debug:
    // Serial.print("[ESP-NOW] Send status: ");
    // Serial.println(status == ESP_NOW_SEND_SUCCESS ? "OK" : "FAIL");
}

// ─────────────────────────────────────────────────────────────────
// SETUP
// ─────────────────────────────────────────────────────────────────
void setup() {
    Serial.begin(115200);

    // Set ESP32 to Station mode (no router needed)
    WiFi.mode(WIFI_STA);
    WiFi.disconnect();

    Serial.print("[ESP-NOW] My MAC: ");
    Serial.println(WiFi.macAddress());

    // Initialize ESP-NOW
    if (esp_now_init() != ESP_OK) {
        Serial.println("[ESP-NOW] ERROR: Init failed. Halting.");
        while (true) { delay(1000); }
    }

    // Register callbacks
    esp_now_register_send_cb(onDataSent);
    esp_now_register_recv_cb(onDataReceived);

    // Register peer (the other ESP32)
    memcpy(peerInfo.peer_addr, peerMac, 6);
    peerInfo.channel = 0;       // Auto-select channel
    peerInfo.encrypt = false;   // Phase 4: enable AES-128 here

    if (esp_now_add_peer(&peerInfo) != ESP_OK) {
        Serial.println("[ESP-NOW] ERROR: Failed to add peer. Check MAC address.");
    } else {
        Serial.println("[ESP-NOW] Bridge Ready. Waiting for data...");
    }
}

// ─────────────────────────────────────────────────────────────────
// LOOP: Read from Python (USB Serial) → send wirelessly via ESP-NOW
// ─────────────────────────────────────────────────────────────────
void loop() {
    if (Serial.available()) {
        // Read a full JSON line from Python (terminated by \n)
        String payload = Serial.readStringUntil('\n');
        payload.trim();

        if (payload.length() == 0) return;

        // ESP-NOW max payload: 250 bytes
        if (payload.length() > MAX_PAYLOAD) {
            Serial.println("[ESP-NOW] WARNING: Payload too large, truncating.");
            payload = payload.substring(0, MAX_PAYLOAD);
        }

        // Send wirelessly to the peer ESP32
        esp_err_t result = esp_now_send(
            peerMac,
            (uint8_t*)payload.c_str(),
            payload.length()
        );

        if (result != ESP_OK) {
            Serial.println("[ESP-NOW] Send error: " + String(esp_err_to_name(result)));
        }
    }
}
