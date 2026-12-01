#!/usr/bin/python3
# luna_web.py - LUNA-Pi stage 0: the test page (http://192.168.44.1). Runs as the user luna-web, not as root
#
# History:
#   0.0.4  2026-12-01  the action "wifitest" (test of the Wi-Fi recovery)
#   0.0.1  2026-11-30  first version
#
# - It only reads status.json (written by luna_net.py)
# - "Restart", "Shut down" and "Test the recovery" write one word to a file. luna-power.service (root) accepts only
#   these three words
# - They are accepted only from this page itself: Host and Origin must be the address of the Pi, and the header
#   X-LUNA is needed (a page of another site cannot send it without permission). There is no PIN in this test:
#   anyone connected to the Wi-Fi of the Pi can restart it
import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get('LUNA_PORT', '80'))
ADDRESS = os.environ.get('LUNA_ADDRESS', '192.168.44.1')
HOST = ADDRESS + ('' if PORT == 80 else ':%d' % PORT)
RUN_DIR = os.environ.get('LUNA_RUN', '/run/luna-stage0')
HERE = os.path.dirname(os.path.abspath(__file__))
ACTIONS = ('reboot', 'poweroff', 'wifitest')
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    server_version = 'LUNA-Pi'
    sys_version = ''
    timeout = 10

    def send(self, code, body, ctype='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', CSP)
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self):
        if self.headers.get('Host', '') == HOST:
            return True
        self.send(421, {'ok': False, 'msg': 'Open http://%s' % HOST})
        return False

    def do_GET(self):
        if not self.host_ok():
            return
        if self.path == '/':
            with open(os.path.join(HERE, 'index.html'), 'rb') as f:
                return self.send(200, f.read(), 'text/html; charset=utf-8')
        if self.path == '/api/status':
            try:
                with open(os.path.join(RUN_DIR, 'status.json'), encoding='utf-8') as f:
                    st = json.load(f)
            except (OSError, ValueError):
                return self.send(503, {'ok': False, 'msg': 'starting'})
            return self.send(200, st)
        self.send(404, {'ok': False, 'msg': 'not found'})

    def do_POST(self):
        if not self.host_ok():
            return
        if self.path != '/api/power':
            return self.send(404, {'ok': False, 'msg': 'not found'})
        if self.headers.get('Origin', '') != 'http://' + HOST or self.headers.get('X-LUNA', '') != '1':
            return self.send(403, {'ok': False, 'msg': 'only from the page of the Pi'})
        n = self.headers.get('Content-Length', '')
        if not (n.isascii() and n.isdigit() and 0 < int(n) <= 16):
            return self.send(400, {'ok': False, 'msg': 'bad request'})
        action = self.rfile.read(int(n)).decode('ascii', 'replace')
        if action not in ACTIONS:
            return self.send(400, {'ok': False, 'msg': 'bad request'})
        path = os.path.join(RUN_DIR, 'req', 'request')
        try:
            with open(path + '.tmp', 'w', encoding='ascii') as f:
                f.write(action)
            os.replace(path + '.tmp', path)
        except OSError:
            return self.send(500, {'ok': False, 'msg': 'failed'})
        self.send(200, {'ok': True, 'action': action})

    def log_message(self, fmt, *args):
        pass   # no access log (it would only fill the memory)


class Server(ThreadingHTTPServer):
    daemon_threads = True


if __name__ == '__main__':
    print('LUNA-Pi stage 0 page: http://%s' % HOST, flush=True)
    try:
        Server(('0.0.0.0', PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)
