# Door Privacy Switch

***Developed with assistance from ChatGPT.***

An ESP32 detects a door opening using a magnetic reed switch, then switches apps or workspaces over Bluetooth or HTTP. A reed switch made for doors/windows (a magnetic door-contact sensor) is particularly convenient. The device triggers once and must be "armed" again after each opening.

## Hardware

- ESP32-C3 SuperMini Plus (or an ESP32 with suitable pin changes)
- Reed switch and magnet — GPIO 0 to GND
- Pushbutton — GPIO 21 to GND
- Optional external indicator LEDs (GPIO 1, 2, 3; use appropriate resistors)

The reed switch and button use internal pull-ups. The sketch assumes a WS2812 RGB LED on GPIO 8 (built-in on some boards).

## Setup

1. Open `esp32/sensor/sensor.ino` in Arduino IDE. Install the ESP32 board package (Arduino-ESP32 3.x) and the **OneButton** and **HijelHID_BLEKeyboard** libraries. Select **Tools → Partition Scheme → Huge APP (3MB No OTA/1MB SPIFFS)**. Alternatively, with `arduino-cli`, compile using:

   ```bash
   arduino-cli compile --fqbn esp32:esp32:esp32c3:PartitionScheme=huge_app esp32/sensor
   ```

   Upload using `arduino-cli upload` with the same FQBN and your serial port.

2. Create `esp32/sensor/arduino_secrets.h` with your Wi-Fi credentials:

   ```cpp
   #define SECRET_SSID "your-wifi-name"
   #define SECRET_PASSWORD "your-wifi-password"
   ```

3. Upload to the ESP32. The default mode is **iPad**: pair the ESP32 as a Bluetooth keyboard. When the door opens, it sends **Cmd + Tab** to switch apps. (Make sure to pick an appropriate app to switch to :).) A short button press arms the sensor (only when the door is closed again); holding for 1.5 seconds toggles *stealth* for the external LEDs.
4. For **generic HTTP mode**, the ESP32 sends a POST request to `/reed` on port `8080` when the door opens. You can write a receiver to do **anything you like** with that request. `server/server.py` is just an example: it switches to XFCE workspace 4 using `wmctrl` (requires `wmctrl` and an X11 desktop session). To try it, run `python3 server/server.py` on the receiving computer, then from that computer send `curl -X POST 'http://ESP32_IP/device?device=generic'`. The ESP32 uses the requesting computer's IP as its HTTP target.

Check status at `http://ESP32_IP/stats`. The onboard RGB indicator shows green (armed and connected), yellow (triggered), or red (disconnected). Connection means **Wi-Fi** in generic mode and **Bluetooth** in iPad/desktop mode. The RGB LED is not affected by stealth.

**Note:** The HTTP endpoints have no authentication. Use only on a trusted local network.
