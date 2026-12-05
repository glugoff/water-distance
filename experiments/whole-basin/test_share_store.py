import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from share_store import backup, start_share_server

class SharedRoutes(unittest.TestCase):
    def test_round_trip_duplicate_reopen_and_backup(self):
        source = {
            "a": [55.78657631, 48.98505451],
            "b": [55.78651781, 49.02732841],
            "route": [[55.78657631, 48.98505451], [55.78651781, 49.02732841]],
            "distanceM": 2640.125, "locks": ["Тестовый шлюз"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routes.sqlite"
            srv = start_share_server(path, 0)
            url = "http://127.0.0.1:" + str(srv.server_port) + "/api/shared"
            def request(path="", value=None):
                body = json.dumps(value).encode() if value is not None else None
                try:
                    with urlopen(Request(url+path, body, {"Content-Type": "application/json"}), timeout=3) as res:
                        return res.status, json.load(res)
                except HTTPError as err:
                    return err.code, json.load(err)
            try:
                status, shared = request(value=source)
                self.assertEqual(status, 201)
                self.assertRegex(shared["id"], r"^[A-Za-z0-9_-]{16}$")
                self.assertEqual(request(value=source), (200, shared))
                self.assertEqual(request("/" + shared["id"]), (200, source))
                self.assertEqual(request("/aaaaaaaaaaaaaaaa")[0], 404)
                self.assertEqual(request(value=dict(source, distanceM=-1))[0], 400)
                self.assertEqual(request(value=dict(source, a=[91, 0]))[0], 400)
                self.assertEqual(request(value=dict(source, route=[[0, 0]]))[0], 400)
                self.assertEqual(request(value=dict(source, distanceM=float("nan")))[0], 400)
                self.assertEqual(request(value=dict(source, locks=["x"*161]))[0], 400)
                dest = Path(tmp) / "backup.sqlite"
                backup(path,dest)
            finally:
                srv.shutdown()
                srv.server_close()
                srv.db.close()
            restored = start_share_server(dest, 0)
            try:
                url = "http://127.0.0.1:" + str(restored.server_port) + "/api/shared"
                self.assertEqual(request("/" + shared["id"]), (200, source))
            finally:
                restored.shutdown()
                restored.server_close()
                restored.db.close()

if __name__ == "__main__":
    unittest.main()
