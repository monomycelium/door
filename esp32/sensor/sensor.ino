#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <HijelHID_BLEKeyboard.h>
#include <OneButton.h>

#include "arduino_secrets.h"

// Pins
#define REED_PIN 0
#define RESET_PIN 21
#define LED_PIN_BLUE 1
#define LED_PIN_REED 2
#define LED_PIN_TRIG 3
#define LED_PIN_BOARD 8  // WS2812 RGB LED (ESP32-C3 SuperMini Plus)

// State
bool triggered = true;  // Must be reset before triggering
bool stealth = true;   // Disable LEDs

enum Device {
    GENERIC,  // HTTP request
    DESKTOP,  // Bluetooth: Cmd + 4
    IPAD      // Bluetooth: Cmd + Tab
};

const char* const DEVICE_NAMES[] = {
    "generic", "desktop", "ipad"
};

Device device = IPAD;
String ip = "192.168.18.22";  // Default HTTP target

WebServer server(80);
HijelHID_BLEKeyboard keyboard("especially", "mashrafi", 100);
OneButton resetButton;

bool doorClosed() {
    return digitalRead(REED_PIN) == LOW;
}

// Short press: arm the device if the door is closed.
void resetByButton() {
    if (triggered && doorClosed()) {
        triggered = false;
        Serial.println("Reset by button");
    }
}

// Long press: toggle stealth regardless of door state.
void toggleStealth() {
    stealth = !stealth;
    Serial.println(stealth ? "Stealth on" : "Stealth off");
}

// Update device and/or stealth from HTTP parameters.
void updateSettings() {
    if (server.hasArg("device")) {
        Device previous = device;
        String name = server.arg("device");

        device = GENERIC;  // Default for unrecognised names
        for (int i = 0; i < 3; i++) {
            if (name == DEVICE_NAMES[i]) {
                device = static_cast<Device>(i);
                break;
            }
        }

        if (device == GENERIC) {
            ip = server.client().remoteIP().toString();

            if (previous != GENERIC) {
                keyboard.end();
                Serial.println("Bluetooth stopped");
            }
        } else if (previous == GENERIC) {
            keyboard.begin();
            Serial.println("Bluetooth started");
        }

        Serial.println("Device: " + String(DEVICE_NAMES[device]));
    }

    if (server.hasArg("stealth")) {
        stealth = server.arg("stealth") == "true";
        Serial.println(stealth ? "Stealth on" : "Stealth off");
    }
}

void setupServer() {
    server.on("/reset", HTTP_POST, []() {
        updateSettings();

        if (!triggered) {
            server.send(409, "text/plain", "Nothing to reset");
        } else if (!doorClosed()) {
            server.send(409, "text/plain", "Cannot reset: door is open");
        } else {
            triggered = false;
            Serial.println("Reset");
            server.send(200, "text/plain", "Reset");
        }
    });

    server.on("/device", HTTP_POST, []() {
        updateSettings();
        server.send(200, "text/plain", "OK");
    });

    server.on("/stats", HTTP_GET, []() {
        String json = "{";
        json += "\"uptime_seconds\":" + String(millis() / 1000UL);
        json += ",\"triggered\":" + String(triggered ? "true" : "false");
        json += ",\"door_closed\":" + String(doorClosed() ? "true" : "false");
        json += ",\"device\":\"" + String(DEVICE_NAMES[device]) + "\"";
        json += ",\"stealth\":" + String(stealth ? "true" : "false");
        json += ",\"bluetooth_ready\":" +
                String(device != GENERIC && keyboard.isPaired() ? "true" : "false");
        json += ",\"ip\":\"" + ip + "\"";
        json += "}";

        server.send(200, "application/json", json);
    });

    server.begin();
}

// Notify the configured HTTP receiver.
void httpTrigger() {
    HTTPClient http;
    http.begin("http://" + ip + ":8080/reed");

    int code = http.POST("");

    if (code == 200) {
        Serial.println("Sent HTTP request");
    } else if (code <= 0) {
        Serial.println("HTTP failed: " + http.errorToString(code));
    } else {
        Serial.println("HTTP returned status " + String(code));
    }

    http.end();
}

// Send Bluetooth keyboard shortcut.
void bleTrigger() {
    if (!keyboard.isPaired()) {
        Serial.println("Bluetooth not ready");
        return;
    }

    keyboard.tap(device == IPAD ? KEY_TAB : KEY_4, KEY_MOD_LGUI);
    Serial.println("Sent Bluetooth keys");
}

// Update LED indicators.

void updateLEDs(bool closed) {
    bool bleReady = device != GENERIC && keyboard.isPaired();

    // External LEDs: active-high
    digitalWrite(LED_PIN_REED, !stealth && closed ? HIGH : LOW);
    digitalWrite(LED_PIN_TRIG, !stealth && triggered ? HIGH : LOW);
    digitalWrite(LED_PIN_BLUE, !stealth && bleReady ? HIGH : LOW);

    // Onboard RGB LED:
    // Red = disconnected, yellow = triggered,
    // Blue = armed via Bluetooth, green = armed via HTTP.
    // All LEDs are off in stealth mode.
    bool disconnected = device == GENERIC
        ? WiFi.status() != WL_CONNECTED
        : !bleReady;

    // -1 = off, 0 = red, 1 = yellow, 2 = blue, 3 = green
    int status = stealth ? -1 :
                 disconnected ? 0 :
                 triggered ? 1 :
                 device == GENERIC ? 3 : 2;

    // Update only when status changes.
    static int lastStatus = -2;

    if (status != lastStatus) {
        lastStatus = status;

        if (status == -1) rgbLedWrite(LED_PIN_BOARD, 0, 0, 0);
        else if (status == 0) rgbLedWrite(LED_PIN_BOARD, 16, 0, 0);
        else if (status == 1) rgbLedWrite(LED_PIN_BOARD, 16, 16, 0);
        else if (status == 2) rgbLedWrite(LED_PIN_BOARD, 0, 0, 16);
        else rgbLedWrite(LED_PIN_BOARD, 0, 16, 0);
    }

    // For boards with an ordinary active-low onboard LED:
    // digitalWrite(LED_PIN_BOARD,
    //              !stealth && !disconnected && !triggered ? LOW : HIGH);
}

void setup() {
    Serial.begin(115200);
    Serial.setTxTimeoutMs(0); // Native USB must not block without a monitor.

    pinMode(REED_PIN, INPUT_PULLUP);

    // Button: short press = reset, long press = stealth.
    resetButton.setup(RESET_PIN, INPUT_PULLUP, true);
    resetButton.setPressMs(1500);
    resetButton.attachClick(resetByButton);
    resetButton.attachLongPressStart(toggleStealth);

    // Initialise onboard RGB LED to off.
    rgbLedWrite(LED_PIN_BOARD, 0, 0, 0);

    // For boards with an ordinary active-low onboard LED:
    // pinMode(LED_PIN_BOARD, OUTPUT);
    // digitalWrite(LED_PIN_BOARD, HIGH);

    pinMode(LED_PIN_BLUE, OUTPUT);
    pinMode(LED_PIN_REED, OUTPUT);
    pinMode(LED_PIN_TRIG, OUTPUT);

    WiFi.begin(SECRET_SSID, SECRET_PASSWORD);
    Serial.println("Connecting to Wi-Fi");

    while (WiFi.status() != WL_CONNECTED) {
        delay(500);
    }

    Serial.println("Connected as " + WiFi.localIP().toString());
    setupServer();
    keyboard.begin();  // Default device is IPAD
}

void loop() {
    resetButton.tick();
    server.handleClient();

    bool closed = doorClosed();

    // Trigger once when the armed device detects an open door.
    if (!triggered && !closed) {
        triggered = true;
        Serial.println("Triggered");

        if (device == GENERIC) httpTrigger();
        else bleTrigger();
    }

    updateLEDs(closed);
}
