"""Optional local-only dashboard and aggregate counter store."""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

MSK = timezone(timedelta(hours=3))
LABELS = {
    "views": "Открытия карты", "browser_days": "Браузеры по дням (оценка)",
    "route_ok": "Успешные расчёты", "shares": "Новые ссылки",
    "link_reads": "Открытия сохранённых маршрутов",
    "point_not_in_water": "Нет воды рядом", "no_connected_path": "Нет связного пути",
    "query_budget_exceeded": "Расчёт не успел", "busy": "Сервер занят",
    "router_unavailable": "Движок недоступен", "route_bad": "Некорректные точки",
    "route_other": "Прочие ошибки",
}
GEO = ("point_not_in_water", "no_connected_path", "query_budget_exceeded")
FAIL = GEO + ("busy", "router_unavailable", "route_bad", "route_other")
CSS = """
*{box-sizing:border-box}body{background:#eaf3f2;color:#173137;font:16px system-ui,sans-serif;margin:0}
main{max-width:900px;margin:auto;padding:24px 14px 44px}h1{margin:0;font-size:clamp(26px,5vw,40px)}
h2{font-size:20px;margin:0 0 8px}p{line-height:1.48}.muted{color:#3a5e61;font-size:14px}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}a{color:#075b62}.pill,button{display:inline-block;border:0;border-radius:10px;padding:10px 13px;font:inherit}
.pill{background:white;color:#075b62;text-decoration:none}.pill[aria-current]{background:#0f646a;color:white}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:9px}
.card,section{background:white;border:1px solid #d6e6e5;border-radius:14px;padding:14px}
.card strong{display:block;font-size:26px}.card span{font-size:14px}section{margin-top:16px}.scroll{overflow:auto}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}th,td{padding:9px 7px;border-bottom:1px solid #e8efee}
td:last-child{text-align:right}input{display:block;padding:10px;margin:6px 0 12px;max-width:100%;font:inherit}button{background:#0f646a;color:white;cursor:pointer}
form.inline{display:inline-block;margin-top:16px}.plot{display:block;width:100%;height:auto}.plot text{fill:#385b60;font:10px system-ui}.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:13px}.legend span{display:inline-flex;align-items:center;gap:6px}.legend i{width:12px;height:3px;border-radius:2px}.trend .scroll{margin:4px 0 10px}.error{color:#882e20}
"""
UPSERT = """INSERT INTO aggregate(day,kind,cell,n) VALUES(?,?,?,?)
            ON CONFLICT(day,kind,cell) DO UPDATE SET n=n+excluded.n"""
def today():
    return datetime.now(MSK).date()

def connect(path):
    db = sqlite3.connect(path, timeout=2, isolation_level="DEFERRED")
    db.execute("CREATE TABLE IF NOT EXISTS aggregate(day TEXT,kind TEXT,cell TEXT,n INTEGER,PRIMARY KEY(day,kind,cell)) WITHOUT ROWID")
    return db

def clean_rows(rows, day):
    if not isinstance(rows,list) or len(rows)>1024:
        raise ValueError()
    for r in rows:
        if not isinstance(r,dict) or set(r)!={"Day","Kind","Cell","N"}:
            raise ValueError()
        d,k,c,n=(r[x] for x in ("Day","Kind","Cell","N"))
        if d not in (day.isoformat(),(day-timedelta(days=1)).isoformat()) or not isinstance(k,str) or k not in LABELS or type(n) is not int or not 1<=n<=100_000:
            raise ValueError()
        if c!="":
            if k not in GEO or not isinstance(c,str) or not re.fullmatch(r"-?\d{1,3},-?\d{1,3}",c):
                raise ValueError()
            lat,lon=map(int,c.split(","))
            if not -85<=lat<=85 or not -180<=lon<=180 or c!=f"{lat},{lon}":
                raise ValueError()
        yield (d,k,c,n)

def page(title, body):
    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)} · По воде</title><style>{CSS}</style></head><body><main>{body}</main></body></html>').encode()

def aggregate_period(db, days, end):
    if days is None:
        raw=db.execute("""SELECT substr(day,1,7),kind,SUM(n) FROM aggregate
                          WHERE cell='' GROUP BY 1,kind ORDER BY 1""").fetchall()
    else:
        start=end-timedelta(days=days-1)
        raw=db.execute("SELECT day,kind,n FROM aggregate WHERE day>=? AND cell='' ORDER BY day",
                       (str(start),)).fetchall()
    per={}
    totals={}
    for d,k,n in raw:
        per.setdefault(d,{})[k]=n
        totals[k]=totals.get(k,0)+n
    if not per:
        return [],totals
    if days is None:
        current=date.fromisoformat(next(iter(per))+"-01")
        last=end.replace(day=1)
        keys=[]
        while current<=last:
            keys.append(current.strftime("%Y-%m"))
            current=(current.replace(day=28)+timedelta(days=4)).replace(day=1)
    else:
        first=date.fromisoformat(next(iter(per)))
        keys=[(first+timedelta(days=i)).isoformat() for i in range((end-first).days+1)]
    return [(k,per.get(k,{})) for k in keys],totals

def chart(rows, monthly):
    series=[
        ("Открытия карты","#17627c",None,[n.get("views",0) for _,n in rows]),
        ("Успешные расчёты","#08765f",None,[n.get("route_ok",0) for _,n in rows]),
        ("Неудачные расчёты","#a4441e","5 4",[sum(n.get(k,0) for k in FAIL) for _,n in rows]),
    ]
    maximum=max((max(s[3],default=0) for s in series),default=0)
    heading='<section class="trend"><h2>Динамика</h2><p class="muted">'+("По месяцам" if monthly else "По дням")+', время Москвы.</p>'
    if not maximum:
        return heading+'<p class="muted">Пока нет открытий карты или расчётов за этот период.</p></section>'
    # Wide timelines can be scrolled without forcing the whole page wider.
    width=max(340,min(1400,52+len(rows)*15))
    left, right, top, bottom=42,width-12,12,128
    x=lambda i: (left+right)/2 if len(rows)==1 else left+i*(right-left)/(len(rows)-1)
    step=max(1,(maximum+3)//4)
    ymax=step*4
    y=lambda v: bottom-v*(bottom-top)/ymax
    lines=[]
    for t in range(0,5):
        v=t*step
        lines.append(f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#d9e7e6"/>'
                     f'<text x="{left-5}" y="{y(v)+3:.1f}" text-anchor="end">{v}</text>')
    tick_count=min(5,len(rows))
    for i in [0] if tick_count==1 else [round(t*(len(rows)-1)/(tick_count-1)) for t in range(tick_count)]:
        k=rows[i][0]
        label=k[5:]+"."+k[:4] if monthly else k[8:]+"."+k[5:7]
        anchor="middle" if len(rows)==1 else ("end" if i==len(rows)-1 else "start" if i==0 else "middle")
        lines.append(f'<text x="{x(i):.1f}" y="148" text-anchor="{anchor}">{label}</text>')
    for name,color,dash,values in series:
        if len(values)>1:
            pts=" ".join(f"{x(i):.1f},{y(v):.1f}" for i,v in enumerate(values))
            attr=f' stroke-dasharray="{dash}"' if dash else ""
            lines.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2.5"{attr}/>')
    for name,color,dash,values in series:
        for i,v in enumerate(values):
            if v or len(values)==1:
                r=3.5
                lines.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{r}" fill="{color}"><title>{name}: {v} ({rows[i][0]})</title></circle>')
    legend="".join(f'<span><i style="background:{color}"></i>{name}</span>' for name,color,_,_ in series)
    return (heading+f'<div class="scroll"><svg class="plot" style="min-width:{width}px" viewBox="0 0 {width} 158" role="img" '
            'aria-label="Динамика открытий карты, успешных и неудачных расчётов; точные значения в таблице ниже">'
            +"".join(lines)+'</svg></div><div class="legend">'+legend+'</div></section>')

def dashboard(db, days):
    end=today()
    monthly=days is None
    rows,totals=aggregate_period(db,days,end)
    blocks="".join(f'<div class="card"><strong>{totals.get(k,0):,}</strong><span>{LABELS[k]}</span></div>'.replace(",","&nbsp;")
                   for k in ("views","browser_days","route_ok","shares","link_reads"))
    blocks+=f'<div class="card"><strong>{sum(totals.get(k,0) for k in FAIL)}</strong><span>Неудачные расчёты</span></div>'
    nav='<nav aria-label="Период">'+''.join(f'<a class="pill" href="/stats?days={k}"'+(' aria-current="page"' if days==n else '')+f'>{label}</a>'
        for n,k,label in ((7,"7","7 дней"),(30,"30","30 дней"),(None,"all","За всё время")))+'</nav>'
    history=[]
    for d,z in reversed(rows):
        history.append(f'<tr><td>{d}</td><td>{z.get("views",0)}</td><td>{z.get("browser_days",0)}</td><td>{z.get("route_ok",0)}</td><td>{sum(z.get(k,0) for k in FAIL)}</td><td>{z.get("shares",0)}</td></tr>')
    if not history:
        history.append('<tr><td colspan="6">Пока нет данных за этот период.</td></tr>')
    reason="".join(f'<tr><td>{LABELS[k]}</td><td>{totals.get(k,0)}</td></tr>' for k in FAIL)
    geo_start=end-timedelta(days=180 if monthly else days-1)
    cells=db.execute("SELECT cell,kind,SUM(n) AS count FROM aggregate WHERE day>=? AND cell<>'' GROUP BY cell,kind ORDER BY count DESC,cell LIMIT 20",(str(geo_start),)).fetchall()
    area=[]
    for cell,k,n in cells:
        a,b=map(int,cell.split(","))
        area.append(f'<tr><td><a rel="noreferrer" href="https://www.openstreetmap.org/#map=8/{a+.5}/{b+.5}">{a}…{a+1}°, {b}…{b+1}°</a></td><td>{LABELS[k]}</td><td>{n}</td></tr>')
    focus=(''.join(area) if area else '<tr><td colspan="3">Пока нет данных за этот период.</td></tr>')
    geo_note=" Показаны только последние 180 дней." if monthly else ""
    return page("Статистика",'<h1>Статистика «По воде»</h1><p class="muted">Дни по Москве. Данные собираются с момента включения.</p>'+nav
        +'<div class="grid">'+blocks+'</div><p class="muted">Оценка браузеров суммируется по дням, а не по людям: у браузера только отметка о визите до полуночи. Повторные расчёты, включая перетаскивание, считаются отдельно.</p>'
        +chart(rows,monthly)
        +'<section><h2>Причины отказов</h2><table><thead><tr><th>Причина</th><th>Попытки</th></tr></thead><tbody>'+reason+'</tbody></table></section>'
        +'<section><h2>Где не построилось</h2><p class="muted">Клетки 1 × 1° вокруг А и Б, не точные точки. Одна попытка может попасть в два района. Сетевые ошибки сюда не входят.'+geo_note+'</p>'
        +'<div class="scroll"><table><thead><tr><th>Район на карте</th><th>Причина</th><th>Попытки</th></tr></thead><tbody>'+focus+'</tbody></table></div></section>'
        +'<section><h2>'+("По месяцам" if monthly else "По дням")+'</h2><div class="scroll"><table><thead><tr><th>Период</th><th>Открытия</th><th>Браузеры*</th><th>Успешно</th><th>Неудачно</th><th>Новые ссылки</th></tr></thead><tbody>'+''.join(history)+'</tbody></table></div></section>'
        +'<form class="inline" method="post" action="/stats/logout"><button>Выйти</button></form>')

def login(message=""):
    return page("Вход",'<h1>Статистика «По воде»</h1><section><h2>Вход</h2>'
        + (f'<p class="error">{html.escape(message)}</p>' if message else '')
        +'<form method="post" action="/stats"><label for="pw">Пароль</label><input id="pw" name="password" type="password" autocomplete="current-password" maxlength="64" required><button>Войти</button></form></section>')

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)
    def log_message(self,*args):
        pass
    def send(self,status,data=b"",extra=None,ctype="text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type",ctype)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Robots-Tag","noindex, nofollow")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length",str(len(data)))
        for k,v in (extra or {}).items():
            self.send_header(k,v)
        self.end_headers()
        try:
            if self.command!="HEAD": self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):
            pass
    def authenticated(self):
        try:
            c=SimpleCookie(self.headers.get("Cookie","")).get("__Host-pov_stats_session")
            if not c: return False
            token=c.value
            if not re.fullmatch(r"\d{10}\.[0-9a-f]{32}\.[0-9a-f]{64}",token): return False
            value,sig=token.rsplit(".",1)
            now=int(time.time())
            return now<int(value.split(".",1)[0])<=now+28800 and hmac.compare_digest(self.server.sign(value),sig)
        except (ValueError,CookieError):
            return False
    def do_HEAD(self):
        self.do_GET()
    def do_GET(self):
        u=urlsplit(self.path)
        if u.path!="/stats":
            return self.send(404)
        if not self.authenticated():
            return self.send(200,login())
        days={"days=all":None,"days=30":30}.get(u.query,7)
        self.send(200,dashboard(self.server.db,days))
    def do_POST(self):
        if self.path=="/internal/counts":
            return self.count()
        if self.path not in ("/stats","/stats/logout"):
            return self.send(404)
        origin=self.headers.get("Origin")
        same_origin=self.headers.get("Sec-Fetch-Site")=="same-origin"
        # Some privacy settings suppress Origin on form navigation. Accept
        # that case only with the browser's same-origin fetch metadata.
        if origin!=self.server.origin and not (origin in (None,"null") and same_origin):
            return self.send(403,login("Открой страницу статистики по её адресу и попробуй снова."))
        cookie="__Host-pov_stats_session={}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={}"
        if self.path=="/stats/logout":
            return self.send(303,extra={"Location":"/stats","Set-Cookie":cookie.format("",0)})
        attempts=self.server.attempts
        now=time.monotonic()
        while attempts and now-attempts[0]>=1800: attempts.popleft()
        if len(attempts)>=5:
            return self.send(429,login("Слишком много попыток. Попробуй позже."),{"Retry-After":str(max(1,int(1800-now+attempts[0])))})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=512 or self.headers.get_content_type()!="application/x-www-form-urlencoded":
                return self.send(400,login("Не удалось прочитать пароль."))
            values=parse_qs(self.rfile.read(n).decode(),max_num_fields=2).get("password",[])
            if len(values)!=1 or not 1<=len(values[0])<=64:
                return self.send(400,login("Введи пароль."))
            supplied=hashlib.pbkdf2_hmac("sha256",values[0].encode(),self.server.salt,300_000)
        except (ValueError,TimeoutError):
            return self.send(400,login("Не удалось прочитать пароль."))
        if not hmac.compare_digest(supplied,self.server.digest):
            attempts.append(now)
            return self.send(401,login("Неверный пароль."))
        attempts.clear()
        value=f"{int(time.time())+28800}.{secrets.token_hex(16)}"
        token=value+"."+self.server.sign(value)
        self.send(303,extra={"Location":"/stats","Set-Cookie":cookie.format(token,28800)})
    def count(self):
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=131072 or self.headers.get_content_type()!="application/json":
                return self.send(400)
            d=today()
            rows=list(clean_rows(json.loads(self.rfile.read(n)),d))
            with self.server.db:
                self.server.db.executemany(UPSERT,rows)
                if self.server.last_prune!=d:
                    self.server.db.execute("DELETE FROM aggregate WHERE cell<>'' AND day<?",(str(d-timedelta(days=180)),))
                    self.server.last_prune=d
        except (ValueError,TimeoutError,RecursionError):
            return self.send(400)
        except sqlite3.Error:
            return self.send(503)
        self.send(204)

class Server(HTTPServer):
    def __init__(self,addr,db,origin,salt,digest):
        super().__init__(addr,Handler)
        self.db=db
        self.origin=origin
        self.salt=salt
        self.digest=digest
        self.key=secrets.token_bytes(32)
        self.attempts=deque()
        self.last_prune=None
    def sign(self,v):
        return hmac.new(self.key,v.encode(),hashlib.sha256).hexdigest()
    def handle_error(self,*args):
        # Do not retain request data.
        pass

if __name__=="__main__":
    salt,digest=(bytes.fromhex(x) for x in os.environ["POV_STATS_PASSWORD_HASH"].split(":"))
    if len(salt)!=16 or len(digest)!=32:
        raise ValueError("invalid password hash")
    with Server(("127.0.0.1",int(os.environ.get("POV_STATS_PORT","8188"))),connect(os.environ["POV_STATS_DB"]),
                os.environ["POV_STATS_ORIGIN"],salt,digest) as server:
        server.serve_forever()
