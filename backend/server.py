"""
HTTP front door for the EV Charging Station Allocation System.

Backend layer: this file (network, JSON API) and station.py (semaphore + mutex logic).
It also serves the files in ../frontend so the whole app runs from one command.

Standard library only. ThreadingHTTPServer handles each request on its own thread, so
concurrent API calls reach Station genuinely in parallel; Station's mutex and counting
semaphore are what keep the shared state correct.

Run (from the project root):  python backend/server.py [--port 8000] [--chargers 3] [--speed 60]
"""

import argparse
import json
import mimetypes
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from station import RequestError, Station

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(BASE_DIR, "..", "frontend"))
MAX_BODY = 64 * 1024


class Handler(BaseHTTPRequestHandler):
    station = None
    server_version = "EVStation/1.0"

    # ---- plumbing
    def log_message(self, fmt, *args):
        if self.path.startswith("/api/") and self.command == "GET" and "state" in self.path:
            return  # keep the console readable while the dashboard polls
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError("Invalid Content-Length header.")
        if length > MAX_BODY:
            raise RequestError("Request body is too large.", 413)
        if length == 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise RequestError("Request body is not valid JSON.")

    def _serve_static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.realpath(os.path.join(FRONTEND_DIR, rel))
        if not full.startswith(os.path.realpath(FRONTEND_DIR) + os.sep) or not os.path.isfile(full):
            return self._send_json({"error": "Not found."}, 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # ---- routing
    def _dispatch(self, method):
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        st = self.station
        q = lambda k: (query.get(k) or [""])[0]
        try:
            if method == "GET":
                if path == "/api/state":
                    return self._send_json(st.snapshot())
                if path == "/api/stats":
                    return self._send_json(st.snapshot()["stats"])
                if path == "/api/chargers":
                    return self._send_json({"chargers": st.snapshot()["chargers"]})
                if path == "/api/queue":
                    return self._send_json({"queue": st.snapshot()["queue"]})
                if path == "/api/history":
                    return self._send_json(st.history(q("q"), q("status"), q("charger")))
                if path == "/api/settings":
                    return self._send_json(st.snapshot()["settings"])
                if path.startswith("/api/"):
                    return self._send_json({"error": "Unknown endpoint."}, 404)
                return self._serve_static(path)

            if not path.startswith("/api/"):
                return self._send_json({"error": "Not found."}, 404)
            body = self._read_json()

            if path == "/api/requests":
                return self._send_json(st.request_charge(body), 201)
            if path == "/api/simulate":
                return self._send_json(st.simulate_arrivals(int(body.get("count", 8))))
            if path == "/api/settings":
                return self._send_json(st.update_settings(body))
            if path == "/api/reset":
                return self._send_json(st.reset(bool(body.get("clear_history"))))
            m = re.fullmatch(r"/api/chargers/(\d+)/(complete|release)", path)
            if m:
                if m.group(2) == "complete":
                    return self._send_json(st.complete_session(m.group(1)))
                if st.release_charger(m.group(1)):
                    return self._send_json({"released": True})
                return self._send_json({"error": f"Charger {m.group(1)} has no finished session to release.",
                                        "released": False}, 409)
            m = re.fullmatch(r"/api/queue/([A-Za-z0-9-]+)/cancel", path)
            if m:
                return self._send_json(st.cancel_waiting(m.group(1)))
            return self._send_json({"error": "Unknown endpoint."}, 404)
        except RequestError as exc:
            return self._send_json({"error": exc.message, "fields": exc.fields}, exc.status)
        except (ValueError, TypeError) as exc:
            return self._send_json({"error": f"Invalid request: {exc}"}, 400)
        except Exception:
            traceback.print_exc()
            return self._send_json({"error": "Internal server error."}, 500)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def make_server(station, host="127.0.0.1", port=8000):
    handler = type("BoundHandler", (Handler,), {"station": station})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main():
    ap = argparse.ArgumentParser(description="EV Charging Station Allocation System")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--chargers", type=int, default=3, help="number of charging points (semaphore size N)")
    ap.add_argument("--power", type=float, default=50.0, help="charger power in kW")
    ap.add_argument("--speed", type=float, default=60.0, help="demo clock: 1 real second = SPEED charging seconds")
    ap.add_argument("--release-delay", type=float, default=3.0, help="seconds a finished vehicle stays plugged in")
    args = ap.parse_args()

    station = Station(chargers=args.chargers, power_kw=args.power, speed=args.speed,
                      release_delay=args.release_delay,
                      history_path=os.path.join(BASE_DIR, "data", "history.json"))
    server = make_server(station, args.host, args.port)
    print(f"EV Charging Station running at http://{args.host}:{args.port}  "
          f"({args.chargers} charging points)  Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        station.close()
        server.server_close()


if __name__ == "__main__":
    main()
