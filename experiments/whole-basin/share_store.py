"""Private, bounded API for explicitly shared route snapshots."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import zlib
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

ID = re.compile(r"[A-Za-z0-9_-]{16}\Z")
MAX_BODY = 1024 * 1024
MAX_POINTS = 25000
MAX_DB = 256 * 1024 * 1024

def location(p):
    return (isinstance(p, list) and len(p) == 2
            and all(type(v) in (float, int) for v in p)
            and -85 <= p[0] <= 85 and -180 <= p[1] <= 180)

def encode(value):
    if not isinstance(value, dict):
        raise ValueError()
    line = value.get("route")
    a, b, distance = (value.get(key) for key in ("a", "b", "distanceM"))
    if (not isinstance(line, list) or not 2 <= len(line) <= MAX_POINTS
            or not location(a) or not location(b) or not all(map(location, line))
            or type(distance) not in (float, int) or not 0 <= distance <= 40_000_000):
        raise ValueError()
    locks = value.get("locks", [])
    if not isinstance(locks, list) or len(locks) > 64 or any(
            not isinstance(x, str) or len(x) > 160 for x in locks):
        raise ValueError()
    return json.dumps(dict(route=line, a=a, b=b, distanceM=distance, locks=locks),
                      separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")

def open_store(path, *, check_same_thread=True):
    db = sqlite3.connect(path, timeout=3, check_same_thread=check_same_thread)
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    db.execute(f"PRAGMA max_page_count={MAX_DB // page_size}")
    db.execute("""CREATE TABLE IF NOT EXISTS shares (
        id TEXT PRIMARY KEY, digest BLOB NOT NULL UNIQUE, payload BLOB NOT NULL
    ) WITHOUT ROWID""")
    db.commit()
    return db

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *args):
        pass

    def body(self, status, payload):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, obj):
        self.body(status, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self):
        prefix = "/api/shared/"
        route_id = self.path.removeprefix(prefix)
        if not self.path.startswith(prefix) or not ID.fullmatch(route_id):
            return self.json(404, {"code": "not_found"})
        row = self.server.db.execute("SELECT payload FROM shares WHERE id=?", (route_id,)).fetchone()
        if row is None:
            return self.json(404, {"code": "not_found"})
        self.body(200, zlib.decompress(row[0]))

    def do_POST(self):
        if self.path != "/api/shared":
            return self.json(404, {"code": "not_found"})
        if self.headers.get_content_type() != "application/json":
            return self.json(415, {"code": "content_type"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.json(400, {"code": "bad_snapshot"})
        if size > MAX_BODY:
            return self.json(413, {"code": "too_large"})
        if size <= 0:
            return self.json(400, {"code": "bad_snapshot"})
        try:
            payload = encode(json.loads(self.rfile.read(size)))
        except (ValueError, TypeError, RecursionError, TimeoutError):
            return self.json(400, {"code": "bad_snapshot"})
        if len(payload) > MAX_BODY:
            return self.json(413, {"code": "too_large"})
        db = self.server.db
        digest = hashlib.sha256(payload).digest()
        row = db.execute("SELECT id FROM shares WHERE digest=?", (digest,)).fetchone()
        if row is not None:
            return self.json(200, {"id": row[0]})
        now = time.monotonic()
        writes = self.server.writes
        while writes and writes[0] <= now - 60:
            writes.popleft()
        if len(writes) >= 40:
            return self.json(429, {"code": "save_busy"})
        try:
            with db:
                route_id = secrets.token_urlsafe(12)
                db.execute("INSERT INTO shares VALUES (?, ?, ?)", (route_id, digest, zlib.compress(payload, 3)))
        except sqlite3.OperationalError as err:
            code = getattr(err, "sqlite_errorcode", None)
            if code == sqlite3.SQLITE_FULL:
                return self.json(507, {"code": "store_full"})
            return self.json(503, {"code": "store_unavailable"})
        writes.append(now)
        self.json(201, {"id": route_id})

class ShareServer(HTTPServer):
    def handle_error(self, request, client_address):
        # Never emit requests, client addresses or snapshot contents.
        pass

def start_share_server(path, port):
    # Open and validate the persistent SQLite file before declaring readiness.
    server = ShareServer(("127.0.0.1", port), Handler)
    def serve():
        server.serve_forever()
    # Requests are serialized by this listener; the engine has its own listener.
    server.db = open_store(path, check_same_thread=False)
    server.writes = deque()
    Thread(target=serve, name="route-shares", daemon=True).start()
    return server

def backup(db_path, target_path):
    target = Path(target_path)
    temp = target.with_suffix(target.suffix + ".new")
    from contextlib import closing
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(temp)) as dest:
            source.backup(dest, pages=32, sleep=0.1)
    os.replace(temp, target)

if __name__ == "__main__":
    import sys
    backup(sys.argv[1], sys.argv[2])
