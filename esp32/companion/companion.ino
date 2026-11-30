
#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <ArduinoJson.h>
#include <OneButton.h>

#include "arduino_secrets.h"

// Pins
#define BUTTON_PIN 3
#define LED_PIN_BLUE 6
#define OLED_SDA 1
#define OLED_SCL 2
#define OLED_ADDRESS 0x3C

#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64

// Configuration
const char* SENSOR_IP = "192.168.18.195";
const int RECEIVER_PORT = 8080;

const unsigned long POLL_MS = 3000;
const unsigned long DISPLAY_MS = 10000;
const unsigned long LONG_PRESS_MS = 1500;

// Hardware
Adafruit_SSD1306 oled(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1);
OneButton button;

// Display state
bool oledAvailable = false;
bool oledOn = false;
bool alwaysOn = false;
bool displayDirty = true;
unsigned long displayUntil = 0;

// Remote reset
bool resetPending = false;

// Sensor data
enum Device {
    GENERIC,
    DESKTOP,
    IPAD
};

Device device = IPAD;

bool sensorOnline = false;
bool receiverOnline = false;
bool bleReady = false;
bool triggered = true;
bool doorClosed = false;
bool stealth = false;

unsigned long sensorUptime = 0;
String receiverIP = "";

// LED states
enum Status {
    DISCONNECTED,
    TRIGGERED,
    READY_BLE,
    READY_HTTP
};

// Single touch: show OLED for 10 seconds.
void showStats() {
    Serial.println("Display requested");

    if (!alwaysOn) {
        displayUntil = millis() + DISPLAY_MS;
    }

    displayDirty = true;
}

// Long touch: toggle permanent display.
void toggleDisplay() {
    alwaysOn = !alwaysOn;
    displayUntil = 0;
    displayDirty = true;

    Serial.println(alwaysOn ? "Display always on" :
                              "Display automatic off");
}

// Double touch: queue a remote reset.
void requestReset() {
    resetPending = true;
}

// Send POST /reset to the door sensor.
void sendReset() {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("Reset failed: Wi-Fi disconnected");
        return;
    }

    HTTPClient http;
    http.setConnectTimeout(2000);
    http.setTimeout(2000);

    String url = "http://" + String(SENSOR_IP) + "/reset";

    if (!http.begin(url)) {
        Serial.println("Reset failed: HTTP initialization");
        return;
    }

    int code = http.POST("");

    if (code == 200) {
        Serial.println("Sensor reset successfully");
        triggered = false;
        displayDirty = true;
    } else if (code == 409) {
        Serial.println("Reset rejected: " + http.getString());
    } else if (code <= 0) {
        Serial.println("Reset failed: " + http.errorToString(code));
    } else {
        Serial.println("Reset failed: HTTP " + String(code));
    }

    http.end();
}

// Check if the generic HTTP receiver is reachable.
// Requires GET /health on the receiver.
bool checkReceiver() {
    if (receiverIP.length() == 0) return false;

    HTTPClient http;
    String url = "http://" + receiverIP + ":" +
                 String(RECEIVER_PORT) + "/health";

    http.setConnectTimeout(2000);
    http.setTimeout(2000);

    if (!http.begin(url)) return false;

    int code = http.GET();
    http.end();

    return code == 200;
}

// Fetch sensor information over Wi-Fi.
void pollSensor() {
    if (WiFi.status() != WL_CONNECTED) {
        sensorOnline = false;
        receiverOnline = false;
        displayDirty = true;
        return;
    }

    HTTPClient http;
    http.setConnectTimeout(2000);
    http.setTimeout(2000);

    String url = "http://" + String(SENSOR_IP) + "/stats";

    if (!http.begin(url)) {
        sensorOnline = false;
        receiverOnline = false;
        displayDirty = true;
        return;
    }

    int code = http.GET();
    String response = code == 200 ? http.getString() : "";

    Serial.println("URL: " + url);
    Serial.println("HTTP status: " + String(code));

    if (code <= 0)
        Serial.println("HTTP error: " + http.errorToString(code));

    Serial.println("Response: " + response);
    http.end();

    JsonDocument doc;
    DeserializationError error = deserializeJson(doc, response);

    Serial.println("JSON parsing: " + String(error.c_str()));

    if (code != 200 || error || !doc["device"].is<const char*>()) {
        sensorOnline = false;
        receiverOnline = false;
        displayDirty = true;
        Serial.println("Sensor unavailable");
        return;
    }

    sensorOnline = true;
    triggered = doc["triggered"] | true;
    doorClosed = doc["door_closed"] | false;
    stealth = doc["stealth"] | false;
    bleReady = doc["bluetooth_ready"] | false;
    sensorUptime = doc["uptime_seconds"] | 0UL;

    const char* name = doc["device"] | "";

    if (strcmp(name, "generic") == 0) device = GENERIC;
    else if (strcmp(name, "desktop") == 0) device = DESKTOP;
    else device = IPAD;

    // Requires the sensor to include "ip" in /stats.
    receiverIP = doc["ip"] | "";

    receiverOnline = device == GENERIC && checkReceiver();

    displayDirty = true;
}

// Determine status from the latest sensor data.
Status getStatus() {
    if (WiFi.status() != WL_CONNECTED || !sensorOnline)
        return DISCONNECTED;

    bool connected = device == GENERIC ?
                     receiverOnline : bleReady;

    if (!connected) return DISCONNECTED;
    if (triggered) return TRIGGERED;

    return device == GENERIC ? READY_HTTP : READY_BLE;
}

// Blue LED on only when Bluetooth is connected and armed.
void updateLED() {
    bool ready = getStatus() == READY_BLE;
    digitalWrite(LED_PIN_BLUE, ready ? HIGH : LOW);
}

// Format sensor uptime.
String formatUptime(unsigned long seconds) {
    unsigned long days = seconds / 86400;
    unsigned long hours = (seconds / 3600) % 24;
    unsigned long minutes = (seconds / 60) % 60;

    return String(days) + "d " +
           String(hours) + "h " +
           String(minutes) + "m";
}

// Render the status screen.
void drawStats() {
    Status status = getStatus();

    oled.clearDisplay();
    oled.setTextColor(SSD1306_WHITE);

    // Large monochrome status symbol.
    oled.drawCircle(19, 18, 15, SSD1306_WHITE);

    if (status == READY_BLE || status == READY_HTTP) {
        oled.fillCircle(19, 18, 12, SSD1306_WHITE);
    } else {
        oled.setTextSize(2);
        oled.setCursor(13, 11);
        oled.print(status == TRIGGERED ? "!" : "X");
    }

    // Main status information.
    oled.setTextSize(1);
    oled.setCursor(42, 0);

    switch (status) {
        case DISCONNECTED: oled.print("OFFLINE"); break;
        case TRIGGERED:    oled.print("TRIGGERED"); break;
        default:           oled.print("READY"); break;
    }

    oled.setCursor(42, 10);
    oled.print("Mode:");
    if (device == GENERIC) oled.print("HTTP");
    else if (device == IPAD) oled.print("iPad");
    else oled.print("PC");

    oled.setCursor(42, 20);
    oled.print("Door:");
    oled.print(doorClosed ? "Closed" : "Open");

    oled.setCursor(42, 30);
    oled.print("Stl:");
    oled.print(stealth ? "On" : "Off");

    oled.drawLine(0, 40, 127, 40, SSD1306_WHITE);

    oled.setCursor(0, 44);
    oled.print("Up: ");
    oled.print(sensorOnline ? formatUptime(sensorUptime) : "--");

    oled.setCursor(0, 55);
    if (device == GENERIC) {
        oled.print("IP: ");
        oled.print(receiverIP.length() ? receiverIP : "Unknown");
    } else {
        oled.print("BLE: ");
        oled.print(bleReady && sensorOnline ?
                   "Connected" : "Disconnected");
    }

    oled.display();
}

// Turn OLED on/off without losing its buffer.
void updateDisplay() {
    if (!oledAvailable) return;

    bool shouldBeOn = alwaysOn ||
        (displayUntil != 0 &&
         (long)(displayUntil - millis()) > 0);

    if (shouldBeOn != oledOn) {
        oledOn = shouldBeOn;
        oled.ssd1306_command(oledOn ?
                            SSD1306_DISPLAYON :
                            SSD1306_DISPLAYOFF);
        displayDirty = true;
    }

    if (oledOn && displayDirty) {
        drawStats();
        displayDirty = false;
    }
}

void setup() {
    Serial.begin(115200);
    Serial.setTxTimeoutMs(0); // Avoid blocking without a USB monitor.

    // Capacitive touch: HIGH when touched.
    button.setup(BUTTON_PIN, INPUT_PULLUP, true);
    button.setClickMs(400);
    button.setPressMs(LONG_PRESS_MS);

    button.attachClick(showStats);
    button.attachDoubleClick(requestReset);
    button.attachLongPressStart(toggleDisplay);

    // Blue status LED
    pinMode(LED_PIN_BLUE, OUTPUT);
    digitalWrite(LED_PIN_BLUE, LOW);

    // OLED
    Wire.begin(OLED_SDA, OLED_SCL);
    oledAvailable = oled.begin(SSD1306_SWITCHCAPVCC,
                               OLED_ADDRESS);

    Serial.println(oledAvailable ? "OLED found" : "OLED NOT FOUND");

    if (oledAvailable) {
        oled.clearDisplay();
        oled.display();
        oled.ssd1306_command(SSD1306_DISPLAYOFF);
    }

    // Wi-Fi
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(SECRET_SSID, SECRET_PASSWORD);

    Serial.println("Connecting to Wi-Fi...");
}

void loop() {
    button.tick();

    // Process remote reset outside the button callback.
    if (resetPending) {
        resetPending = false;
        sendReset();
    }

    static unsigned long lastPoll = 0;
    static bool firstPoll = true;

    if (firstPoll || millis() - lastPoll >= POLL_MS) {
        firstPoll = false;
        lastPoll = millis();
        pollSensor();
    }

    updateLED();
    updateDisplay();
}
