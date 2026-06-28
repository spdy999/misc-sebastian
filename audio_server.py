#!/usr/bin/env python3
"""
Sebastian audio server — listens on :8765, plays WAV audio sent by n8n.
Start via LaunchAgent (com.sebastian.audioserver.plist) so it runs at login.
"""
import base64, json, os, subprocess, tempfile
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import Thread


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # silence per-request logs

    def do_POST(self):
        if self.path != '/play':
            self.send_response(404)
            self.end_headers()
            return

        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length))
        audio_b64 = body.get('audio', '')
        if not audio_b64:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'missing audio')
            return

        audio_bytes = base64.b64decode(audio_b64)
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
            f.write(audio_bytes)
            tmp = f.name

        def play_and_cleanup():
            subprocess.run(['afplay', tmp])
            os.unlink(tmp)

        Thread(target=play_and_cleanup, daemon=True).start()

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')


if __name__ == '__main__':
    server = HTTPServer(('0.0.0.0', 8765), Handler)
    print('Sebastian audio server listening on :8765', flush=True)
    server.serve_forever()
