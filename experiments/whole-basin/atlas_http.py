"""Private loopback API for the Go basin preview; one bounded, warm atlas reader."""
import argparse
import json
import math
import os
from pathlib import Path
from share_store import start_share_server
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
from atlas_route import Atlas, P, latlon

SNAP_METERS = 500

def coordinate(query, lat, lon):
    a, b = (values[0] if len(values := query.get(k, [])) == 1 else ""
            for k in (lat, lon))
    loc = (float(a), float(b))
    if not all(map(math.isfinite, loc)) or abs(loc[0]) > 84.75 or abs(loc[1]) > 180:
        raise ValueError("coordinate out of range")
    return loc

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def send(self, code, body):
        payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        u = urlsplit(self.path)
        try:
            q = parse_qs(u.query, max_num_fields=8, keep_blank_values=True)
            if u.path == "/healthz":
                return self.send(200, {"ok": True, "engine": "atlas"})
            if u.path == "/api/snap":
                p = coordinate(q, "lat", "lon")
                matches, gap = self.server.atlas.anchor(P(p), SNAP_METERS)
                qlat, qlon = latlon(matches[0].chain[0]) if matches and gap > 0 else p
                return self.send(200, {"Lat": qlat, "Lon": qlon, "Found": bool(matches),
                                       "DistanceM": max(0, gap), "LimitM": SNAP_METERS})
            if u.path == "/api/route":
                a = coordinate(q, "alat", "alon")
                b = coordinate(q, "blat", "blon")
                result = self.server.atlas.route(a, b, max_m=SNAP_METERS, timeout=10)
                code = result.get("error")
                if not code:
                    return self.send(200, result)
                messages = {
                    "point_not_in_water": f"Одна из точек дальше {SNAP_METERS} м от воды в атласе.",
                    "no_connected_path": "В атласе нет непрерывного пути по воде между точками.",
                    "query_budget_exceeded": "Не успел рассчитать маршрут. Попробуй более короткий участок.",
                }
                return self.send(503 if code == "query_budget_exceeded" else 422,
                                 {"code": code, "error": messages[code]})
            self.send(404, {"error": "Нет такого адреса."})
        except ValueError:
            self.send(400, {"error": "Укажи корректные координаты."})

    def log_message(self, *args):
        # Do not store pins in access logs.
        pass

    def do_POST(self):
        self.send(405, {"error": "Используй GET."})

def main():
    p = argparse.ArgumentParser()
    p.add_argument("atlas")
    a = p.parse_args()
    atlas = Atlas(a.atlas)
    for table in ("edges", "vertices", "triangles", "edge_bounds", "triangle_bounds"):
        atlas.db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
    share = start_share_server(os.environ.get("WATER_SHARE_DB", str(Path(a.atlas).with_name("shared-routes.sqlite"))), int(os.environ.get("WATER_SHARE_PORT", "8187")))
    with HTTPServer(("127.0.0.1", int(os.environ.get("WATER_ROUTE_PORT", "8186"))), Handler) as server:
        server.atlas = atlas
        server.serve_forever()

if __name__ == "__main__":
    main()
