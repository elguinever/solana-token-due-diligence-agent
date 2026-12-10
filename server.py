#!/usr/bin/env python3
"""Local web UI for the Solana Token Due-Diligence Agent.

Serves a single HTML page (ui/index.html) and a JSON endpoint
/api/memo?query=<mint-or-ticker> that runs the same pipeline as the
CLI and returns the memo. No build step, no external JS libraries —
the chart is inline SVG drawn from the memo's price history.

Usage:
    python3 server.py [--port 8000]
    # then open http://127.0.0.1:8000/?mint=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
"""

import argparse
import json
import os
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pipeline import Pipeline

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UI_FILE = os.path.join(BASE_DIR, "ui", "index.html")

# One pipeline per process; the clients cache responses in-memory, so a
# second look at the same token in one server session is fast.
_pipeline = None
_lock = threading.Lock()


def get_pipeline():
    global _pipeline
    if _pipeline is None:
        _pipeline = Pipeline(api_key=os.environ.get("COINGECKO_API_KEY"))
    return _pipeline


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _send(self, status, body, content_type):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/memo":
            query = parse_qs(parsed.query).get("query", [""])[0].strip()
            if not query:
                return self._send(400, json.dumps({"error": "missing ?query="}),
                                  "application/json")
            # One analysis at a time: keeps rate limits sane, and the
            # memo is serialized inside the lock so no other request
            # can mutate it mid-serialization.
            with _lock:
                try:
                    memo = get_pipeline().run(query)
                    body = json.dumps(memo)
                except ValueError as exc:
                    return self._send(400, json.dumps({"error": str(exc)}),
                                      "application/json")
                except Exception as exc:  # noqa: BLE001
                    # 500, not 502: this is our own failure, not an
                    # upstream proxy's. Log it instead of swallowing it.
                    traceback.print_exc()
                    return self._send(500, json.dumps({"error": str(exc)}),
                                      "application/json")
            return self._send(200, body, "application/json")
        if parsed.path in ("/", "/index.html"):
            with open(UI_FILE, "r", encoding="utf-8") as fh:
                return self._send(200, fh.read(), "text/html; charset=utf-8")
        return self._send(404, "not found", "text/plain")


def main():
    parser = argparse.ArgumentParser(description="Due-Diligence Agent web UI")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Serving http://{args.host}:{args.port}/ (Ctrl-C to stop)")
    server.serve_forever()


if __name__ == "__main__":
    main()
