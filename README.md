# Door Privacy Switch

***Developed with assistance from ChatGPT.***

An ESP32 detects a door opening using a magnetic reed switch, then switches apps or workspaces over Bluetooth or HTTP. A reed switch made for doors/windows (a magnetic door-contact sensor) is particularly convenient. The device triggers once and must be "armed" again after each opening.

## Hardware

- ESP32-C3 SuperMini Plus (or an ESP32 with suitable pin changes)
- Reed switch and magnet — GPIO 0 to GND
- Pushbutton — GPIO 21 to GND
- Optional external indicator LEDs (GPIO 1, 2, 3; use appropriate resistors)

The reed switch and button use internal pull-ups. The sketch assumes a WS2812 RGB LED on GPIO 8 (built into some boards).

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

3. Upload to the ESP32. The default mode is **iPad**: pair the ESP32 as a Bluetooth keyboard. When the door opens, it sends **Cmd + Tab** to switch apps. (Make sure to pick an appropriate app to switch to! :)) A short button press arms the sensor (only when the door is closed); a double press or a 1.5-second hold toggles *stealth* (all LEDs off).

4. For **generic HTTP mode**, the ESP32 sends a POST request to `/reed` on port `8080` when the door opens. You can write a receiver to do **anything you like** with that request. `server/server.py` is just an example: it switches to XFCE workspace 4 using `wmctrl` (requires `wmctrl` and an X11 desktop session). To try it, run `python3 server/server.py` on the receiving computer, then from that computer send:

   ```bash
   curl -X POST 'http://ESP32_IP/device?device=generic'
   ```

   The ESP32 uses the requesting computer's IP as its HTTP target.

## Optional companion ESP32

`esp32/companion/companion.ino` runs on a second ESP32-C3 to monitor the sensor over Wi-Fi. Its blue LED lights when Bluetooth is connected and the sensor is armed; an optional SSD1306 OLED shows status, door state and uptime. A short button press shows the display for 10 seconds, a double press remotely resets/arms the sensor, and a long press toggles always-on display mode.

Install **OneButton**, **ArduinoJson**, **Adafruit GFX** and **Adafruit SSD1306**, create the companion's `arduino_secrets.h` as above, and set `SENSOR_IP` in the sketch. Generic receiver status additionally needs the sensor to return `"ip"` in `/stats` and the receiver to implement `GET /health`.

## macOS receivers

- `server/mac_server.py` — command-line server with live stats and selectable **Cmd + Tab** or Desktop-switch actions. Example: `python3 server/mac_server.py --action tab --stats`.
- `server/mac_menu.py` — menu bar app with a coloured status indicator, live stats, action selection and a Reset/Arm command. It registers the Mac as the generic receiver on startup.

To run the menu bar app, create a virtual environment and **upgrade pip before installing `rumps`** (an older pip version may fail):

```bash
python3 -m venv ~/.venvs/door-menu
~/.venvs/door-menu/bin/python -m pip install --upgrade pip
~/.venvs/door-menu/bin/python -m pip install rumps
~/.venvs/door-menu/bin/python server/mac_menu.py
```

macOS may require Accessibility/Automation permission for simulated keyboard shortcuts. Stop any other server on port `8080` before launching either Mac receiver.

## Status

Check the sensor at `http://ESP32_IP/stats`. Its onboard RGB indicator shows **blue** (armed and Bluetooth-connected), **green** (armed in generic mode with Wi-Fi connected), **yellow** (triggered), or **red** (disconnected); stealth turns it off. In generic mode, the sensor's green LED checks Wi-Fi connectivity, **not** whether the HTTP receiver is reachable.

**Note:** The sensor's HTTP endpoints have no authentication. Use only on a trusted local network.
