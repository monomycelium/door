#!/usr/bin/env python3
"""macOS door sensor HTTP receiver with an optional live terminal dashboard.

Requires Python 3 standard library only. Run in Terminal/iTerm with Accessibility
permission granted to the terminal application for simulated keyboard shortcuts.
"""

import argparse
import json
import os
import queue
import select
import subprocess
import sys
import termios
import threading
import time
import tty
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

POLL_SECONDS = 3.0
HTTP_TIMEOUT = 2.0
DOUBLE_SPACE_SECONDS = 0.4


def read_http_json(url):
    with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=HTTP_TIMEOUT) as response:
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        return json.load(response)


def reachable(url):
    try:
        with urlopen(url, timeout=HTTP_TIMEOUT) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def switch_action(action, direction):
    if action == "tab":
        script = 'tell application "System Events" to key code 48 using {command down}'
    else:
        code = 124 if direction == "right" else 123
        script = f'tell application "System Events" to key code {code} using {{control down}}'
    result = subprocess.run(["osascript", "-e", script], capture_output=True,
                            text=True, timeout=8, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"osascript exited {result.returncode}")


def format_uptime(value):
    value = int(value or 0)
    days, rem = divmod(value, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    return f"{days}d {hours}h {minutes}m"


class DoorApp:
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()
        self.snapshot = {"online": False, "error": "Waiting for first poll"}
        self.events = queue.Queue()
        self.recent = deque(maxlen=4)
        self.stop = threading.Event()
        self.poll_now = threading.Event()

    def log(self, message):
        self.events.put(f"{datetime.now():%H:%M:%S}  {message}")

    def poll_forever(self):
        previous_online = None
        while not self.stop.is_set():
            try:
                data = read_http_json(f"http://{self.args.sensor_ip}/stats")
                if not isinstance(data, dict) or data.get("device") not in ("generic", "desktop", "ipad"):
                    raise ValueError("Invalid /stats response (missing device)")
                device = data["device"]
                receiver_ip = str(data.get("ip", ""))
                receiver_ok = (reachable(f"http://{receiver_ip}:{self.args.port}/health")
                               if device == "generic" and receiver_ip else False)
                new = {"online": True, "data": data, "receiver_ok": receiver_ok,
                       "checked": datetime.now().strftime("%H:%M:%S")}
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                new = {"online": False, "error": str(exc),
                       "checked": datetime.now().strftime("%H:%M:%S")}
            with self.lock:
                self.snapshot = new
            if previous_online is None or previous_online != new["online"]:
                self.log("Sensor connected" if new["online"] else "Sensor unavailable: " + new.get("error", ""))
            previous_online = new["online"]
            self.poll_now.wait(POLL_SECONDS)
            self.poll_now.clear()

    def reset_sensor(self):
        url = f"http://{self.args.sensor_ip}/reset?device=generic"
        try:
            req = Request(url, data=b"", method="POST")
            with urlopen(req, timeout=HTTP_TIMEOUT) as response:
                self.log(f"Reset: {'OK' if response.status == 200 else 'HTTP ' + str(response.status)}")
        except HTTPError as exc:
            body = exc.read(150).decode("utf-8", "replace").strip()
            self.log(f"Reset rejected (HTTP {exc.code}): {body}")
        except (OSError, ValueError) as exc:
            self.log(f"Reset failed: {exc}")
        finally:
            self.poll_now.set()

    def make_handler(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            def respond(self, code, body):
                payload = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                if urlsplit(self.path).path == "/health":
                    self.respond(200, "OK")
                else:
                    self.respond(404, "Not found")

            def do_POST(self):
                if urlsplit(self.path).path != "/reed":
                    self.respond(404, "Not found")
                    return
                # Only the configured ESP32 is allowed to trigger keyboard input.
                if self.client_address[0] != app.args.sensor_ip:
                    self.respond(403, "Forbidden: unknown sensor IP")
                    app.log(f"Rejected trigger from {self.client_address[0]}")
                    return
                try:
                    switch_action(app.args.action, app.args.direction)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    app.log(f"Action failed: {exc}")
                    self.respond(500, "Action failed; check macOS Accessibility permission")
                    return
                app.log(f"Door opened -> {app.action_label()}")
                self.respond(200, "OK")

            def log_message(self, fmt, *arguments):
                # Prevent HTTP request logs corrupting the live terminal display.
                pass

        return Handler

    def action_label(self):
        if self.args.action == "tab":
            return "Cmd + Tab"
        return f"Ctrl + {self.args.direction.title()} (switch Space)"

    def dashboard(self):
        with self.lock:
            snap = self.snapshot.copy()
        lines = ["DOOR PRIVACY SWITCH  —  MAC SERVER", "=" * 52]
        if not snap["online"]:
            lines += ["STATUS: OFFLINE (sensor unreachable)",
                      f"Reason: {snap.get('error', 'Unknown')}",
                      "Door: --       Armed: --", "Mode: --       Connection: --",
                      "Stealth: --    Uptime: --", "Receiver IP: --"]
        else:
            data = snap["data"]
            mode = data["device"]
            connected = snap["receiver_ok"] if mode == "generic" else bool(data.get("bluetooth_ready", False))
            triggered = bool(data.get("triggered", True))
            status = "DISCONNECTED" if not connected else ("TRIGGERED" if triggered else ("READY · HTTP" if mode == "generic" else "READY · BLE"))
            connection = ("Receiver reachable" if snap["receiver_ok"] else "Receiver unreachable") if mode == "generic" else ("Bluetooth connected" if connected else "Bluetooth disconnected")
            lines += [f"STATUS: {status}",
                      f"Door: {'Closed' if data.get('door_closed') else 'Open'}       Armed: {'No' if triggered else 'Yes'}",
                      f"Mode: {mode.upper()}        {connection}",
                      f"Stealth: {'On' if data.get('stealth') else 'Off'}       Uptime: {format_uptime(data.get('uptime_seconds'))}",
                      f"Receiver IP: {data.get('ip') or '(not supplied by sensor)'}"]
        lines += [f"Sensor: {self.args.sensor_ip}   Last check: {snap.get('checked', '--')}",
                  f"Action: {self.action_label()}   Listening: :{self.args.port}",
                  "-" * 52,
                  "Space: toggle stats   Space x2: reset sensor   Q: quit",
                  "", "Recent events:"]
        lines += list(self.recent)[-4:] or ["(none)"]
        return "\n".join(lines) + "\n"

    def run(self):
        try:
            server = ThreadingHTTPServer((self.args.bind, self.args.port), self.make_handler())
        except OSError as exc:
            print(f"Unable to listen on {self.args.bind}:{self.args.port}: {exc}", file=sys.stderr)
            return 1
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=self.poll_forever, daemon=True).start()
        print(f"Listening on {self.args.bind}:{self.args.port}   Action: {self.action_label()}")
        print(f"Sensor: {self.args.sensor_ip}   GET /health   POST /reed")
        if not sys.stdin.isatty():
            print("No interactive terminal: status controls unavailable. Ctrl+C to exit.")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                self.stop.set()
                server.shutdown()
                server.server_close()
            return 0

        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        live = self.args.stats
        pending_space = None
        last_draw = 0.0
        redraw = True
        try:
            tty.setcbreak(fd)  # No Enter needed; Ctrl+C remains a keyboard interrupt.
            print("Space = stats, double-space = reset, Q = quit")
            while True:
                now = time.monotonic()
                if pending_space is not None and now - pending_space >= DOUBLE_SPACE_SECONDS:
                    live = not live
                    pending_space = None
                    redraw = True
                    if not live:
                        sys.stdout.write("\033[2J\033[HStats hidden. Space to show; double-space to reset; Q to quit.\n")
                        sys.stdout.flush()

                while True:
                    try:
                        event = self.events.get_nowait()
                    except queue.Empty:
                        break
                    self.recent.append(event)
                    if not live:
                        print(event)
                    redraw = True

                if live and (redraw or now - last_draw >= 1):
                    sys.stdout.write("\033[2J\033[H" + self.dashboard())
                    sys.stdout.flush()
                    last_draw = now
                    redraw = False

                readable, _, _ = select.select([sys.stdin], [], [], 0.1)
                if readable:
                    key = os.read(fd, 1)
                    if key.lower() == b"q":
                        break
                    if key == b" ":
                        now = time.monotonic()
                        if pending_space is not None and now - pending_space < DOUBLE_SPACE_SECONDS:
                            pending_space = None
                            threading.Thread(target=self.reset_sensor, daemon=True).start()
                        else:
                            pending_space = now
        except KeyboardInterrupt:
            pass
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            self.stop.set()
            server.shutdown()
            server.server_close()
            print("\nServer stopped.")
        return 0


def main():
    parser = argparse.ArgumentParser(description="Door privacy receiver for macOS (Python stdlib only)")
    parser.add_argument("--action", choices=("tab", "desktop"), default="tab",
                        help="Action when /reed is triggered (default: tab)")
    parser.add_argument("--direction", choices=("left", "right"), default="right",
                        help="Direction for --action desktop (default: right)")
    parser.add_argument("--sensor-ip", default="192.168.18.195", help="Door sensor IP")
    parser.add_argument("--bind", default="0.0.0.0", help="Listen address (default: all interfaces)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP server port (default: 8080)")
    parser.add_argument("--stats", action="store_true", help="Start with live stats visible")
    args = parser.parse_args()
    return DoorApp(args).run()


if __name__ == "__main__":
    sys.exit(main())
