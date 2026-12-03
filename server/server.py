from http.server import BaseHTTPRequestHandler, HTTPServer
import subprocess

class ReedHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            # print("Health check")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        else:
            self.send_response(404)
            self.end_headers()
    def do_POST(self):
        if self.path == "/reed":
            print("Reed switch triggered!")

            # Switch XFCE to Workspace 4
            subprocess.run(["wmctrl", "-s", "3"])

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        else:
            self.send_response(404)
            self.end_headers()


server = HTTPServer(("0.0.0.0", 8080), ReedHandler)

print("Listening on port 8080...")
server.serve_forever()
