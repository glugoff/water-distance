import hashlib
import http.client
import json
from threading import Thread
from datetime import timedelta
import unittest
from urllib.parse import urlencode
from stats_dashboard import Server, connect, today

class DashboardTest(unittest.TestCase):
    def test_private_dashboard_and_aggregate(self):
        salt=b"x"*16
        password="fixture-password"
        digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,300_000)
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            db_path=Path(d)/"test.sqlite"
            with Server(("127.0.0.1",0),None,"https://example.test",salt,digest) as s:
                def run():
                    s.db=connect(db_path)
                    old=str(today()-timedelta(days=210))
                    with s.db:
                        s.db.executemany("INSERT INTO aggregate VALUES(?,?,?,?)",[(old,"views","",7),(old,"no_connected_path","20,35",4)])
                    try: s.serve_forever()
                    finally: s.db.close()
                worker=Thread(target=run)
                worker.start()
                def call(method,path,body=None,headers=None):
                    c=http.client.HTTPConnection("127.0.0.1",s.server_port,timeout=3)
                    try:
                        c.request(method,path,body,headers or {})
                        r=c.getresponse()
                        return r.status,r.read().decode(),dict(r.getheaders())
                    finally:c.close()
                day=today().isoformat()
                data=json.dumps([{"Day":day,"Kind":"no_connected_path","Cell":"","N":2},
                                 {"Day":day,"Kind":"no_connected_path","Cell":"55,49","N":2}])
                headers={"Content-Type":"application/json"}
                login={"Origin":"https://example.test","Content-Type":"application/x-www-form-urlencoded"}
                try:
                    self.assertEqual(call("POST","/internal/counts",data,headers)[0],204)
                    self.assertEqual(call("POST","/internal/counts",data.replace("55,49","55.123,49"),headers)[0],400)
                    self.assertNotIn("Причины отказов",call("GET","/stats")[1])
                    self.assertEqual(call("POST","/stats",urlencode({"password":password}),{"Content-Type":login["Content-Type"]})[0],403)
                    for origin,site in (("null","cross-site"),("https://foreign.test","same-origin"),("null","same-site")):
                        self.assertEqual(call("POST","/stats",urlencode({"password":password}),dict(login,**{"Origin":origin,"Sec-Fetch-Site":site}))[0],403)
                    browser=dict(login,**{"Origin":"null","Sec-Fetch-Site":"same-origin"})
                    code,_,r=call("POST","/stats",urlencode({"password":password}),browser)
                    self.assertEqual(code,303)
                    self.assertIn("Secure; HttpOnly; SameSite=Strict",r["Set-Cookie"])
                    cookie=r["Set-Cookie"].split(";",1)[0]
                    auth={"Cookie":cookie}
                    for days in (7,30):
                        code,body,r=call("GET",f"/stats?days={days}",headers=auth)
                        self.assertEqual(code,200)
                        self.assertIn("Причины отказов",body)
                        self.assertIn("55…56°, 49…50°",body)
                        self.assertEqual(r["Cache-Control"],"no-store")
                        self.assertEqual(r["Referrer-Policy"],"same-origin")
                        self.assertIn("<svg class=\"plot\"",body)
                        self.assertNotIn("<strong>7</strong><span>Открытия карты",body)
                    code,body,_=call("GET","/stats?days=all",headers=auth)
                    self.assertEqual(code,200)
                    self.assertIn("<strong>7</strong><span>Открытия карты",body)
                    self.assertIn("По месяцам",body)
                    self.assertIn("последние 180 дней",body)
                    self.assertNotIn("20…21°",body)
                    for _ in range(5):
                        self.assertEqual(call("POST","/stats",urlencode({"password":"wrong"}),login)[0],401)
                    self.assertEqual(call("POST","/stats",urlencode({"password":password}),login)[0],429)
                finally:
                    s.shutdown()
                    worker.join()
if __name__=="__main__":
    unittest.main()
