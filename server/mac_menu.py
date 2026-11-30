#!/usr/bin/env python3
"""Door Privacy Switch: macOS menu-bar HTTP receiver.

Requires: macOS, Python 3.9+, rumps (pip install rumps).
The menu stays responsive while the sensor is polled in the background.

The sensor should implement GET /stats, POST /reset and POST /device.
It should expose its generic receiver target in /stats as "ip".
"""

import argparse
import json
import socket
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import rumps

POLL_SECONDS = 3
HTTP_TIMEOUT = 2
STALE_SECONDS = 12

ACTIONS = {
    "tab": "Cmd + Tab",
    "left": "Switch Desktop Left",
    "right": "Switch Desktop Right",
}
COLORS = {
    "red": "🔴", "yellow": "🟡", "blue": "🔵", "green": "🟢"
}


def uptime_text(seconds):
    try:
        days, remaining = divmod(max(0, int(seconds)), 86400)
        hours, remaining = divmod(remaining, 3600)
        minutes = remaining // 60
        return f"{days}d {hours}h {minutes}m"
    except (ValueError, TypeError):
        return "--"


def get_local_ip_for(sensor_ip):
    """Determine the IPv4 address macOS would use to reach this sensor."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((sensor_ip, 80))  # UDP connect only selects a route; no packet sent.
        return sock.getsockname()[0]


def http_ok(url):
    try:
        with urlopen(url, timeout=HTTP_TIMEOUT) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def execute_action(choice):
    """Send macOS keyboard shortcut to the frontmost app/Desktop."""
    if choice == "tab":
        script = 'tell application "System Events" to key code 48 using {command down}'
    else:
        code = 123 if choice == "left" else 124
        script = f'tell application "System Events" to key code {code} using {{control down}}'

    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True, text=True, timeout=8, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"osascript exit {result.returncode}")


class DoorMenu(rumps.App):
    def __init__(self, args):
        super().__init__("Door Privacy Switch", title=COLORS["red"], quit_button=None)
        self.args = args
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.poll_now = threading.Event()
        self.action = {"desktop": args.direction, "tab": "tab"}[args.action]
        self.snapshot = {"online": False, "error": "Waiting for sensor", "checked_at": "--"}
        self.last_event = "Starting..."
        self.server = None

        # Read-only status rows. Only update menu objects on the UI thread.
        self.status_row = rumps.MenuItem("🔴  Sensor offline")
        self.door_row = rumps.MenuItem("Door: --   |   Armed: --")
        self.connection_row = rumps.MenuItem("Connection: --")
        self.mode_row = rumps.MenuItem("Mode: --   |   Stealth: --")
        self.uptime_row = rumps.MenuItem("Sensor uptime: --")
        self.receiver_row = rumps.MenuItem("Receiver IP: --")
        self.sensor_row = rumps.MenuItem(f"Sensor: {args.sensor_ip}")
        self.checked_row = rumps.MenuItem("Last checked: --")
        self.event_row = rumps.MenuItem("Last event: --")

        self.action_menu = rumps.MenuItem("Action on door opening")
        self.action_rows = {}
        for choice, label in ACTIONS.items():
            item = rumps.MenuItem(label, callback=lambda _sender, c=choice: self.select_action(c))
            self.action_menu.add(item)
            self.action_rows[choice] = item

        self.menu = [
            self.status_row,
            self.door_row,
            self.connection_row,
            self.mode_row,
            self.uptime_row,
            self.receiver_row,
            self.sensor_row,
            self.checked_row,
            rumps.separator,
            self.action_menu,
            rumps.MenuItem("Reset / Arm sensor (and select Mac)", callback=self.on_reset),
            rumps.MenuItem("Connect this Mac as receiver", callback=self.on_register),
            rumps.separator,
            self.event_row,
            rumps.separator,
            rumps.MenuItem("Quit Door Privacy Switch", callback=self.on_quit),
        ]
        self.refresh_action_checks()
        self.timer = rumps.Timer(self.refresh_ui, 1.0)

    def note(self, message):
        with self.lock:
            self.last_event = f"{datetime.now():%H:%M:%S}  {message}"
        print(message, flush=True)

    def choose_action(self):
        with self.lock:
            return self.action

    def select_action(self, choice):
        with self.lock:
            self.action = choice
        self.refresh_action_checks()
        self.note(f"Action: {ACTIONS[choice]}")

    def refresh_action_checks(self):
        choice = self.choose_action()
        for action, row in self.action_rows.items():
            row.state = (action == choice)
        self.action_menu.title = "Action on door opening: " + ACTIONS[choice]

    def post_sensor(self, path, success_label):
        try:
            req = Request(f"http://{self.args.sensor_ip}{path}", data=b"", method="POST")
            with urlopen(req, timeout=HTTP_TIMEOUT) as response:
                self.note(success_label if response.status == 200 else f"HTTP {response.status}")
        except HTTPError as exc:
            body = exc.read(200).decode("utf-8", errors="replace").strip()
            self.note(f"HTTP {exc.code}: {body or exc.reason}")
        except (OSError, ValueError) as exc:
            self.note(f"Sensor request failed: {exc}")
        finally:
            self.poll_now.set()

    def spawn(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def on_reset(self, _sender):
        # The sensor's updateSettings() runs before its reset checks.
        # Therefore device=generic registers this Mac even if reset returns 409.
        self.spawn(self.post_sensor, "/reset?device=generic", "Sensor armed / reset")

    def on_register(self, _sender):
        self.spawn(self.post_sensor, "/device?device=generic", "Mac registered as HTTP receiver")

    def poll_sensor(self):
        while not self.stop.is_set():
            now = datetime.now().strftime("%H:%M:%S")
            try:
                req = Request(f"http://{self.args.sensor_ip}/stats",
                              headers={"Accept": "application/json"})
                with urlopen(req, timeout=HTTP_TIMEOUT) as response:
                    data = json.load(response)
                if not isinstance(data, dict) or data.get("device") not in ("generic", "desktop", "ipad"):
                    raise ValueError("/stats lacks a valid device")

                receiver_ip = str(data.get("ip") or "")
                local_ip = get_local_ip_for(self.args.sensor_ip)
                receiver_ok = (
                    data["device"] == "generic" and receiver_ip == local_ip
                    and http_ok(f"http://{receiver_ip}:{self.args.port}/health")
                )
                snapshot = {"online": True, "data": data, "receiver_ok": receiver_ok,
                            "local_ip": local_ip, "checked_at": now,
                            "checked_mono": time.monotonic()}
            except (OSError, ValueError, TypeError) as exc:
                snapshot = {"online": False, "error": str(exc), "checked_at": now,
                            "checked_mono": time.monotonic()}

            with self.lock:
                self.snapshot = snapshot

            self.poll_now.wait(POLL_SECONDS)
            self.poll_now.clear()

    def refresh_ui(self, _timer=None):
        with self.lock:
            snap = self.snapshot.copy()
            recent = self.last_event

        data = snap.get("data", {})
        online = snap.get("online", False) and (
            time.monotonic() - snap.get("checked_mono", time.monotonic()) < STALE_SECONDS
        )
        if not online:
            color, summary = "red", "SENSOR OFFLINE"
            self.door_row.title = "Door: --   |   Armed: --"
            self.connection_row.title = "Connection: --"
            self.mode_row.title = "Mode: --   |   Stealth: --"
            self.uptime_row.title = "Sensor uptime: --"
            self.receiver_row.title = "Receiver IP: --"
            self.checked_row.title = f"Last checked: {snap.get('checked_at', '--')}"
        else:
            mode = data["device"]
            connected = bool(snap["receiver_ok"]) if mode == "generic" else bool(data.get("bluetooth_ready"))
            triggered = bool(data.get("triggered", True))
            if not connected:
                color, summary = "red", "DISCONNECTED"
            elif triggered:
                color, summary = "yellow", "TRIGGERED"
            else:
                color = "green" if mode == "generic" else "blue"
                summary = "READY · HTTP" if mode == "generic" else "READY · BLE"

            self.door_row.title = (
                f"Door: {'Closed' if data.get('door_closed') else 'Open'}"
                f"   |   Armed: {'No' if triggered else 'Yes'}"
            )
            if mode == "generic":
                connection = "Mac receiver reachable" if connected else "Mac receiver not registered / unreachable"
            else:
                connection = "Bluetooth connected" if connected else "Bluetooth disconnected"
            self.connection_row.title = "Connection: " + connection
            self.mode_row.title = f"Mode: {mode.upper()}   |   Stealth: {'On' if data.get('stealth') else 'Off'}"
            self.uptime_row.title = "Sensor uptime: " + uptime_text(data.get("uptime_seconds"))
            self.receiver_row.title = f"Receiver IP: {data.get('ip') or '(add ip to /stats)'}"
            self.checked_row.title = f"Last checked: {snap.get('checked_at', '--')}"

        self.title = COLORS[color]
        self.status_row.title = f"{COLORS[color]}  {summary}"
        self.event_row.title = "Last event: " + recent[:100]

    def make_handler(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            def respond(self, code, text):
                data = text.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                self.respond(200, "OK") if urlsplit(self.path).path == "/health" else self.respond(404, "Not found")

            def do_POST(self):
                if urlsplit(self.path).path != "/reed":
                    self.respond(404, "Not found")
                    return
                if self.client_address[0] != app.args.sensor_ip:
                    app.note(f"Blocked /reed from {self.client_address[0]}")
                    self.respond(403, "Forbidden")
                    return
                action = app.choose_action()
                try:
                    execute_action(action)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    app.note(f"Action failed: {exc}")
                    self.respond(500, "Action failed; check macOS permissions")
                    return
                app.note(f"Door opened → {ACTIONS[action]}")
                self.respond(200, "OK")

            def log_message(self, *_args):
                pass

        return Handler

    def on_quit(self, _sender):
        self.stop.set()
        self.poll_now.set()
        self.timer.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        rumps.quit_application()

    def start(self):
        try:
            self.server = ThreadingHTTPServer((self.args.bind, self.args.port), self.make_handler())
        except OSError as exc:
            raise SystemExit(f"Cannot listen on {self.args.bind}:{self.args.port}: {exc}") from exc
        self.server.daemon_threads = True
        self.spawn(self.server.serve_forever)
        self.spawn(self.poll_sensor)
        if not self.args.no_register:
            self.on_register(None)
        self.timer.start()
        self.run()


def main():
    parser = argparse.ArgumentParser(description="macOS door privacy menu bar receiver")
    parser.add_argument("--sensor-ip", default="192.168.18.195")
    parser.add_argument("--bind", default="0.0.0.0", help="HTTP listen address")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--action", choices=("tab", "desktop"), default="tab")
    parser.add_argument("--direction", choices=("left", "right"), default="right")
    parser.add_argument("--no-register", action="store_true",
                        help="Do not automatically switch ESP32 into generic mode on launch")
    args = parser.parse_args()
    DoorMenu(args).start()


if __name__ == "__main__":
    main()
