"""MYRA database API. Python standard library only.

Env: API_KEY (32+ chars), GITHUB_TOKEN, GITHUB_REPO (owner/name), SAVE_INTERVAL (seconds, default 30), PORT.
"""
import hmac
import json
import logging
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from github_sync import GitHubSync, github_request
from store import Store

log = logging.getLogger("myra-db")


class Saver:
    def __init__(self, store, sync):
        self.store, self.sync, self.saved = store, sync, store.version
        self.lock, self.error = threading.Lock(), None

    def flush(self):
        with self.lock:
            if self.store.version == self.saved:
                return
            version, data = self.store.dump()
            try:
                self.sync.save(data)
                self.saved, self.error = version, None
            except Exception as exc:  # keep running and retry on the next tick
                self.error = str(exc)
                log.error("save failed: %s", exc)


def make_server(store, api_key, saver=None, host="0.0.0.0", port=10000):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/health":
                return self._send(404, {"error": "not found"})
            self._send(200, {"ok": True, "save_ok": not (saver and saver.error)})

        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            given = self.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {api_key}".encode()):
                return self._send(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                if self.path != "/rpc" or not 0 < length <= 1_000_000:
                    return self._send(400, {"error": "bad request"})
                request = json.loads(self.rfile.read(length))
                self._send(200, {"result": store.call(request["method"], request.get("args", []), request.get("kwargs"))})
            except (ValueError, KeyError, TypeError):
                self._send(400, {"error": "bad request"})
            except Exception:
                log.exception("request failed")
                self._send(500, {"error": "server error"})

        def log_message(self, *args):
            pass  # never log request contents

    return ThreadingHTTPServer((host, port), Handler)


def main():
    logging.basicConfig(level=logging.INFO)
    env = os.environ
    api_key = env.get("API_KEY", "")
    if len(api_key) < 32:
        sys.exit("API_KEY must be at least 32 characters")
    sync = GitHubSync(env["GITHUB_REPO"], github_request(env["GITHUB_TOKEN"]))
    store = Store()
    data = sync.load()  # fails loudly instead of starting empty
    if data:
        store.load(data)
    saver = Saver(store, sync)
    server = make_server(store, api_key, saver, port=int(env.get("PORT", 10000)))
    stop = threading.Event()

    def autosave():
        while not stop.wait(int(env.get("SAVE_INTERVAL", 30))):
            saver.flush()

    def shutdown(*_):
        stop.set()
        threading.Thread(target=server.shutdown).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    threading.Thread(target=autosave, daemon=True).start()
    log.info("database API ready")
    server.serve_forever()
    saver.flush()


if __name__ == "__main__":
    main()
