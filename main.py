"""CYBERDECK: FastAPI + PTY-терминал + реальные метрики + Google-вход + много языков + кибер-набор (аудит/разведка)."""
import asyncio
import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import langs
import statscol
from ptyx import PtySession

BASE = Path(__file__).parent.resolve()
DATA = Path(os.environ.get("CYBERDECK_DATA") or (BASE / "data")).expanduser().resolve()
WORKSPACE = Path(os.environ.get("CYBERDECK_ROOT") or (BASE / "workspace")).expanduser().resolve()
for d in (DATA, WORKSPACE, WORKSPACE / "users"):
    d.mkdir(parents=True, exist_ok=True)

CLOUD = bool(os.environ.get("RENDER") or os.environ.get("CYBERDECK_CLOUD") or os.environ.get("HOST", "127.0.0.1") not in ("127.0.0.1", "localhost", "::1"))
GOOGLE_CLIENT_ID = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
ADMINS = {e.strip().lower() for e in (os.environ.get("CYBERDECK_ADMIN_EMAILS") or "").split(",") if e.strip()}
PUBLIC_SHELL = os.environ.get("CYBERDECK_PUBLIC_SHELL", "0") == "1"
SECRET_ENV = {"CYBERDECK_PASSWORD", "CYBERDECK_SECRET", "GOOGLE_CLIENT_SECRET"}
PASSWORD = os.environ.get("CYBERDECK_PASSWORD") or ""
if not GOOGLE_CLIENT_ID and not PASSWORD:
    PASSWORD = secrets.token_urlsafe(12)
    print("=" * 60, f"\n CYBERDECK: GOOGLE_CLIENT_ID не задан, вход по временному паролю:\n   {PASSWORD}\n" + "=" * 60, flush=True)
SECRET = (os.environ.get("CYBERDECK_SECRET") or secrets.token_hex(32)).encode()
if CLOUD and not os.environ.get("CYBERDECK_SECRET"):
    print("ВНИМАНИЕ: CYBERDECK_SECRET не задан — сессии сбросятся при перезапуске.", flush=True)
TOKEN_TTL = 30 * 86400
FAILS: dict = {}
SAMPLE_PY = 'import os, platform\n\nprint("CYBERDECK online")\nprint("OS     :", platform.platform())\nprint("CPU    :", os.cpu_count(), "logical cores")\n'


# ----------------------------------------------------------------- users / sessions
@dataclass
class User:
    sub: str
    email: str
    name: str
    picture: str
    admin: bool

    @property
    def shell(self) -> bool:
        return self.admin or PUBLIC_SHELL


_users_lock = threading.Lock()
USERS_FILE = DATA / "users.json"


def upsert_user(info: dict) -> bool:
    with _users_lock:
        try:
            db = json.loads(USERS_FILE.read_text("utf-8"))
        except Exception:
            db = {}
        new = info["sub"] not in db
        rec = db.get(info["sub"], {"created": int(time.time())})
        rec.update(email=info["email"], name=info["name"], picture=info["picture"], last=int(time.time()))
        db[info["sub"]] = rec
        USERS_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=1), "utf-8")
        return new


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(data: str) -> str:
    return hmac.new(SECRET, data.encode(), hashlib.sha256).hexdigest()


def make_token(u: dict) -> str:
    body = b64u(json.dumps({**u, "x": int(time.time()) + TOKEN_TTL}, ensure_ascii=False).encode())
    return f"{body}.{sign(body)}"


def read_token(tok: str) -> Optional[User]:
    try:
        body, sig = tok.split(".", 1)
        if not hmac.compare_digest(sig, sign(body)):
            return None
        p = json.loads(unb64u(body))
        if p["x"] < time.time():
            return None
        return User(p["s"], p["e"], p["n"], p.get("p", ""), is_admin(p["e"], p["s"]))
    except Exception:
        return None


def is_admin(email: str, sub: str = "") -> bool:
    if sub == "local":
        return True
    if ADMINS:
        return email.lower() in ADMINS
    return not CLOUD  # локально, без списка админов — единственный пользователь = владелец


def client_ip(conn) -> str:
    xff = conn.headers.get("x-forwarded-for")
    return xff.split(",")[0].strip() if xff else (conn.client.host if conn.client else "?")


def cur_user(request: Request) -> User:
    u = read_token(request.cookies.get("cd_token", ""))
    if not u:
        raise HTTPException(401, "auth required")
    return u


def admin_only(u: User = Depends(cur_user)) -> User:
    if not u.admin:
        raise HTTPException(403, "Только для владельца (CYBERDECK_ADMIN_EMAILS)")
    return u


def ws_user(ws: WebSocket) -> Optional[User]:
    u = read_token(ws.cookies.get("cd_token", ""))
    origin = ws.headers.get("origin")
    if not u or (origin and urllib.parse.urlparse(origin).netloc != ws.headers.get("host")):
        return None
    return u


RL: dict = {}


def rate(u: User, key: str, n: int = 30, per: int = 60):
    now, k = time.time(), (u.sub, key)
    RL[k] = [t for t in RL.get(k, []) if now - t < per]
    if len(RL[k]) >= n:
        raise HTTPException(429, "Слишком часто, подождите минуту")
    RL[k].append(now)


def user_root(u: User) -> Path:
    r = WORKSPACE if u.sub == "local" else WORKSPACE / "users" / re.sub(r"[^A-Za-z0-9_-]", "_", u.sub)[:64]
    if not r.exists():
        r.mkdir(parents=True, exist_ok=True)
        (r / "hello.py").write_text(SAMPLE_PY, encoding="utf-8")
        (r / "notes.md").write_text("# CYBERDECK workspace\n\nТвоя личная папка. Её видят редактор и терминал.\n", encoding="utf-8")
    return r


def clean_env(u: User, root: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.setdefault("LANG", "C.UTF-8")
    if not u.admin:
        env["HOME"] = str(root)
    return env


def limit_preexec(u: User):
    if u.admin or os.name == "nt":
        return None

    def f():
        import resource
        for r, v in ((resource.RLIMIT_NPROC, 256), (resource.RLIMIT_FSIZE, 200 * 2**20), (resource.RLIMIT_CPU, 120), (resource.RLIMIT_CORE, 0)):
            with contextlib.suppress(Exception):
                resource.setrlimit(r, (v, v))
    return f


# ----------------------------------------------------------------- stats: сервер + агент ноутбука
COLLECTOR = statscol.Collector(WORKSPACE.anchor or "/")
SERVER_INFO = statscol.static_info()
STATS: dict = {}
AGENTS: dict = {}  # sub -> {"stats","info","ts"}


async def sampler():
    global STATS
    while True:
        try:
            STATS = await asyncio.to_thread(COLLECTOR.sample)
        except Exception as e:
            print("sampler error:", e, flush=True)
        await asyncio.sleep(1)


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(sampler())
    yield
    task.cancel()


app = FastAPI(title="CYBERDECK", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                         "Cross-Origin-Opener-Policy": "same-origin-allow-popups"})
    return resp


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/config")
def config():
    return {"google_client_id": GOOGLE_CLIENT_ID, "password_login": not GOOGLE_CLIENT_ID}


def set_session(response: Response, request: Request, payload: dict):
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie("cd_token", make_token(payload), max_age=TOKEN_TTL, httponly=True, samesite="lax", secure=secure)


def throttle(request: Request):
    ip, now = client_ip(request), time.time()
    recent = [t for t in FAILS.get(ip, []) if now - t < 300]
    FAILS[ip] = recent
    if len(recent) >= 10:
        raise HTTPException(429, "Слишком много попыток. Подождите 5 минут.")
    return recent


class GoogleBody(BaseModel):
    credential: str = Field(max_length=4096)


def _tokeninfo(cred: str) -> dict:
    url = "https://oauth2.googleapis.com/tokeninfo?id_token=" + urllib.parse.quote(cred)
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read())


@app.post("/api/auth/google")
async def auth_google(body: GoogleBody, request: Request, response: Response):
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(400, "GOOGLE_CLIENT_ID не настроен на сервере")
    recent = throttle(request)
    try:
        t = await asyncio.to_thread(_tokeninfo, body.credential)
    except Exception:
        recent.append(time.time())
        raise HTTPException(401, "Google не подтвердил вход")
    if t.get("aud") != GOOGLE_CLIENT_ID or t.get("iss") not in ("accounts.google.com", "https://accounts.google.com") \
            or str(t.get("email_verified")).lower() != "true" or int(t.get("exp", 0)) < time.time():
        recent.append(time.time())
        raise HTTPException(401, "Токен Google недействителен")
    info = {"sub": str(t["sub"]), "email": t["email"], "name": t.get("name") or t["email"].split("@")[0], "picture": t.get("picture", "")}
    new = upsert_user(info)
    set_session(response, request, {"s": info["sub"], "e": info["email"], "n": info["name"], "p": info["picture"]})
    return {"ok": True, "new": new, "name": info["name"]}


class LoginBody(BaseModel):
    password: str = Field(max_length=256)


@app.post("/api/login")
async def login(body: LoginBody, request: Request, response: Response):
    if GOOGLE_CLIENT_ID:
        raise HTTPException(404, "Вход по паролю отключён")
    recent = throttle(request)
    if not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        recent.append(time.time())
        await asyncio.sleep(1)
        raise HTTPException(401, "Неверный пароль")
    set_session(response, request, {"s": "local", "e": "local@localhost", "n": "Оператор", "p": ""})
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("cd_token")
    return {"ok": True}


@app.get("/api/me")
def me(u: User = Depends(cur_user)):
    return {"ok": True, "name": u.name, "email": u.email, "picture": u.picture, "admin": u.admin, "shell": u.shell, "cloud": CLOUD}


@app.get("/api/sysinfo")
def sysinfo(u: User = Depends(cur_user)):
    return {**SERVER_INFO, "root": user_root(u).name if u.sub != "local" else str(WORKSPACE)}


# ----------------------------------------------------------------- агент ноутбука
def agent_token(sub: str) -> str:
    return f"ag1.{b64u(sub.encode())}.{sign('agent|' + sub)}"


@app.get("/api/agent/token")
def get_agent_token(u: User = Depends(cur_user)):
    return {"token": agent_token(u.sub), "online": u.sub in AGENTS and time.time() - AGENTS[u.sub]["ts"] < 6}


@app.post("/api/agent/push")
async def agent_push(request: Request):
    auth = request.headers.get("authorization", "")
    try:
        _, b, sig = auth.removeprefix("Bearer ").strip().split(".")
        sub = unb64u(b).decode()
        if not hmac.compare_digest(sig, sign("agent|" + sub)):
            raise ValueError
    except Exception:
        raise HTTPException(401, "bad agent token")
    raw = await request.body()
    if len(raw) > 60_000:
        raise HTTPException(413, "too big")
    d = json.loads(raw)
    if not isinstance(d.get("stats"), dict) or not isinstance(d["stats"].get("cpu"), list):
        raise HTTPException(400, "bad payload")
    AGENTS[sub] = {"stats": d["stats"], "info": d.get("info") if isinstance(d.get("info"), dict) else {}, "ts": time.time()}
    return {"ok": True}


# ----------------------------------------------------------------- websockets
TERMS: dict = {}


@app.websocket("/ws/term")
async def ws_term(ws: WebSocket):
    u = ws_user(ws)
    if not u or not u.shell:
        await ws.close(code=4401)
        return
    if TERMS.get(u.sub, 0) >= (12 if u.admin else 3):
        await ws.close(code=4429)
        return
    await ws.accept()
    root = user_root(u)
    env = clean_env(u, root)
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    try:
        sess = PtySession(cwd=str(root), env=env, limits=not u.admin)
    except Exception as e:
        await ws.send_text(f"\r\n[не удалось запустить шелл: {e}]\r\n")
        await ws.close()
        return
    TERMS[u.sub] = TERMS.get(u.sub, 0) + 1

    async def out():
        while True:
            data = await sess.queue.get()
            if not data:
                return
            await ws.send_bytes(data)

    async def inp():
        while True:
            try:
                m = json.loads(await ws.receive_text())
            except ValueError:
                continue
            if m.get("t") == "i":
                sess.write(str(m.get("d", "")).encode())
            elif m.get("t") == "r":
                with contextlib.suppress(Exception):
                    sess.resize(m["r"], m["c"])

    tasks = [asyncio.create_task(out()), asyncio.create_task(inp())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        TERMS[u.sub] = max(0, TERMS.get(u.sub, 1) - 1)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        sess.close()
        with contextlib.suppress(Exception):
            await ws.close()


@app.websocket("/ws/stats")
async def ws_stats(ws: WebSocket):
    u = ws_user(ws)
    if not u:
        await ws.close(code=4401)
        return
    await ws.accept()
    last, last_src = 0, None
    try:
        while True:
            ag = AGENTS.get(u.sub)
            if ag and time.time() - ag["ts"] < 6:
                s, src, info = ag["stats"], "laptop", ag["info"]
            else:
                s, src, info = STATS, "server", SERVER_INFO
            if s and (s.get("ts") != last or src != last_src):
                last, last_src = s.get("ts"), src
                await ws.send_json({**s, "source": src, "info": info, "cloud": CLOUD})
            await asyncio.sleep(0.25)
    except Exception:
        pass


# ----------------------------------------------------------------- files (у каждого пользователя своя папка)
def safe(u: User, rel: str) -> Path:
    root = user_root(u)
    full = (root / (rel or "").lstrip("/\\")).resolve()
    if full != root and root not in full.parents:
        raise HTTPException(400, "Путь вне рабочей папки")
    return full


def rel_of(u: User, p: Path) -> str:
    r = user_root(u)
    return "" if p == r else p.relative_to(r).as_posix()


files = APIRouter(prefix="/api/fs")


class PathBody(BaseModel):
    path: str = Field(max_length=1024)


class WriteBody(PathBody):
    content: str = Field(max_length=5_000_000)


@files.get("/list")
def fs_list(path: str = "", u: User = Depends(cur_user)):
    d = safe(u, path)
    if not d.is_dir():
        raise HTTPException(404, "Папка не найдена")
    entries = []
    for c in d.iterdir():
        with contextlib.suppress(OSError):
            entries.append({"name": c.name, "path": rel_of(u, c), "is_dir": c.is_dir(), "size": c.stat().st_size if c.is_file() else 0})
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {"path": rel_of(u, d), "entries": entries}


@files.get("/read")
def fs_read(path: str, u: User = Depends(cur_user)):
    f = safe(u, path)
    if not f.is_file():
        raise HTTPException(404, "Файл не найден")
    if f.stat().st_size > 2_000_000:
        raise HTTPException(413, "Файл больше 2 МБ")
    raw = f.read_bytes()
    if b"\x00" in raw[:8192]:
        raise HTTPException(415, "Бинарный файл")
    return {"path": rel_of(u, f), "content": raw.decode("utf-8", "replace")}


@files.post("/write")
def fs_write(b: WriteBody, u: User = Depends(cur_user)):
    f = safe(u, b.path)
    if f == user_root(u) or f.is_dir():
        raise HTTPException(400, "Это папка")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(b.content, encoding="utf-8")
    return {"ok": True}


@files.post("/mkdir")
def fs_mkdir(b: PathBody, u: User = Depends(cur_user)):
    safe(u, b.path).mkdir(parents=True, exist_ok=True)
    return {"ok": True}


@files.post("/delete")
def fs_delete(b: PathBody, u: User = Depends(cur_user)):
    f = safe(u, b.path)
    if f == user_root(u):
        raise HTTPException(400, "Нельзя удалить корень рабочей папки")
    if f.is_dir():
        shutil.rmtree(f)
    elif f.exists():
        f.unlink()
    else:
        raise HTTPException(404, "Не найдено")
    return {"ok": True}


app.include_router(files)


# ----------------------------------------------------------------- языки: список, запуск в терминале, запуск файла
@app.get("/api/langs")
def api_langs(u: User = Depends(cur_user)):
    return {"langs": langs.listing()}


@app.get("/api/langs/launch")
def api_launch(id: str, u: User = Depends(cur_user)):
    l = langs.BY_ID.get(id)
    if not l or not u.shell:
        raise HTTPException(404, "Нет такого языка или нет доступа к терминалу")
    if l["shell"]:
        return {"cmd": langs.repl_cmd(l), "name": l["name"]}
    py, rp = sys.executable, str(BASE / "langrepl.py")
    if langs.WIN:
        ps = shutil.which("pwsh") or shutil.which("powershell")
        cmd = f'{"& " if ps else ""}"{py}" "{rp}" {l["id"]}'
    else:
        cmd = f"{shlex.quote(py)} {shlex.quote(rp)} {l['id']}"
    return {"cmd": cmd, "name": l["name"]}


class RunBody(BaseModel):
    path: Optional[str] = None
    code: Optional[str] = Field(default=None, max_length=200_000)
    lang: Optional[str] = None
    timeout: int = Field(15, ge=1, le=120)


@app.post("/api/run")
async def run_code(body: RunBody, u: User = Depends(cur_user)):
    if not u.shell:
        raise HTTPException(403, "Запуск кода отключён для публичных аккаунтов")
    root = user_root(u)
    cleanup = None
    if body.path:
        script = safe(u, body.path)
        if not script.is_file():
            raise HTTPException(400, "Файл не найден")
        lid = body.lang or langs.BY_EXT.get(script.suffix.lstrip(".").lower())
    elif body.code is not None and body.lang in langs.BY_ID:
        lid = body.lang
        fd, name = tempfile.mkstemp(suffix="." + langs.BY_ID[lid]["ext"].split(".")[-1])
        os.write(fd, langs.prepare_snippet(langs.BY_ID[lid], body.code).encode())
        os.close(fd)
        script = cleanup = Path(name)
    else:
        raise HTTPException(400, "Укажите path или code+lang")
    l = langs.BY_ID.get(lid or "")
    if not l or not l["run"]:
        raise HTTPException(400, "Язык файла не распознан")
    if not langs.installed(l):
        raise HTTPException(400, f"{l['name']} не установлен на этой машине")
    env = clean_env(u, root)
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    try:
        out, code, timed, ms = await asyncio.to_thread(langs.run_file, l, str(script), str(root), env, body.timeout, limit_preexec(u))
    finally:
        if cleanup:
            with contextlib.suppress(OSError):
                cleanup.unlink()
    return {"output": out[:200_000], "code": code, "timed_out": timed, "ms": ms, "lang": l["name"]}


# ----------------------------------------------------------------- КИБЕР-НАБОР: разведка и аудит (свои системы / с разрешения)
cyber = APIRouter(prefix="/api/cyber")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}$")
UA = "CYBERDECK-audit/2.0"
RISKY = {21: "FTP", 23: "Telnet", 25: "SMTP", 69: "TFTP", 110: "POP3", 135: "MSRPC", 139: "NetBIOS", 445: "SMB", 512: "rexec", 513: "rlogin",
         514: "rsh", 1433: "MSSQL", 3306: "MySQL", 3389: "RDP", 5432: "PostgreSQL", 5900: "VNC", 6379: "Redis", 9200: "Elasticsearch", 27017: "MongoDB"}
TOP_PORTS = [20, 21, 22, 23, 25, 53, 67, 69, 80, 88, 110, 111, 119, 123, 135, 137, 139, 143, 161, 179, 194, 389, 443, 445, 465, 514, 515, 587, 631, 636,
             873, 993, 995, 1080, 1194, 1433, 1521, 1723, 2049, 2082, 2083, 2181, 2375, 3000, 3128, 3306, 3389, 4444, 5000, 5060, 5432, 5601, 5672, 5900,
             5984, 6379, 6443, 7001, 8000, 8008, 8080, 8081, 8443, 8888, 9000, 9090, 9200, 9300, 10000, 11211, 15672, 27017, 50000]


def public_ip(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise HTTPException(404, f"Не разрешается: {e}")
    ips = [ipaddress.ip_address(i[4][0]) for i in infos]
    if not ips or any(not ip.is_global for ip in ips):
        raise HTTPException(400, "Разрешены только публичные адреса (внутренняя сеть закрыта)")
    return str(ips[0])


def http_json(url: str, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(3_000_000))


def clean_domain(q: str) -> str:
    q = q.strip().lower()
    q = urllib.parse.urlparse(q if "://" in q else "//" + q).hostname or ""
    if not DOMAIN_RE.match(q):
        raise HTTPException(400, "Нужен домен, например example.com")
    return q


@cyber.get("/dns")
async def c_dns(host: str, u: User = Depends(cur_user)):
    rate(u, "dns")
    d = clean_domain(host)

    def q(name, t):
        try:
            return http_json(f"https://dns.google/resolve?name={urllib.parse.quote(name)}&type={t}", timeout=8).get("Answer", [])
        except Exception:
            return []

    types = ["A", "AAAA", "MX", "NS", "TXT", "CAA", "SOA"]
    res = await asyncio.gather(*(asyncio.to_thread(q, d, t) for t in types), asyncio.to_thread(q, "_dmarc." + d, "TXT"))
    recs = {t: [a["data"] for a in r if a.get("type") == {"A": 1, "AAAA": 28, "MX": 15, "NS": 2, "TXT": 16, "CAA": 257, "SOA": 6}[t]] for t, r in zip(types, res)}
    txt = [x.strip('"') for x in recs["TXT"]]
    spf = next((x for x in txt if x.lower().startswith("v=spf1")), None)
    dmarc = next((a["data"].strip('"') for a in res[-1] if "v=dmarc1" in a.get("data", "").lower()), None)
    notes = []
    notes.append("SPF: нет записи — письма можно подделывать от имени домена" if not spf else ("SPF: слабая политика (+all/?all)" if re.search(r"[+?]all", spf) else "SPF: ок"))
    if not dmarc:
        notes.append("DMARC: нет записи")
    else:
        p = re.search(r"p=(\w+)", dmarc)
        notes.append("DMARC: p=" + (p.group(1) if p else "?") + (" (только мониторинг)" if p and p.group(1) == "none" else ""))
    notes.append("CAA: " + ("есть" if recs["CAA"] else "нет (любой УЦ может выпустить сертификат)"))
    return {"domain": d, "records": recs, "spf": spf, "dmarc": dmarc, "notes": notes}


@cyber.get("/whois")
async def c_whois(q: str, u: User = Depends(cur_user)):
    rate(u, "whois", 15)
    q = q.strip().lower()
    try:
        ipaddress.ip_address(q)
        url = "https://rdap.org/ip/" + q
    except ValueError:
        url = "https://rdap.org/domain/" + clean_domain(q)
    try:
        j = await asyncio.to_thread(http_json, url, {"Accept": "application/rdap+json"}, 15)
    except Exception as e:
        raise HTTPException(502, f"RDAP недоступен: {e}")
    ev = {e.get("eventAction"): e.get("eventDate") for e in j.get("events", [])}
    ents = []
    for e in j.get("entities", []):
        vc = (e.get("vcardArray") or [None, []])[1]
        nm = next((x[3] for x in vc if x[0] == "fn"), None)
        ents.append({"roles": e.get("roles"), "name": nm})
    return {"name": j.get("ldhName") or j.get("name"), "handle": j.get("handle"), "status": j.get("status"), "events": ev,
            "ns": [n.get("ldhName") for n in j.get("nameservers", [])], "entities": ents[:6], "country": j.get("country"),
            "range": f"{j.get('startAddress', '')} – {j.get('endAddress', '')}" if j.get("startAddress") else None}


@cyber.get("/subdomains")
async def c_subs(domain: str, u: User = Depends(cur_user)):
    rate(u, "subs", 6)
    d = clean_domain(domain)
    try:
        j = await asyncio.to_thread(http_json, f"https://crt.sh/?q=%25.{d}&output=json", None, 40)
    except Exception as e:
        raise HTTPException(502, f"crt.sh не ответил (он часто перегружен, повторите): {e}")
    names = set()
    for row in j:
        for n in str(row.get("name_value", "")).split("\n"):
            n = n.strip().lower().lstrip("*.")
            if n.endswith(d) and DOMAIN_RE.match(n):
                names.add(n)
    out = sorted(names)
    return {"domain": d, "count": len(out), "names": out[:400]}


@cyber.get("/geoip")
async def c_geoip(q: str, u: User = Depends(cur_user)):
    rate(u, "geoip", 40)
    q = q.strip()
    try:
        ip = str(ipaddress.ip_address(q))
        if not ipaddress.ip_address(ip).is_global:
            raise HTTPException(400, "Это локальный/частный адрес — на карте его нет")
    except ValueError:
        if not HOST_RE.match(q):
            raise HTTPException(400, "Введите IP-адрес (например 8.8.8.8) или домен")
        ip = await asyncio.to_thread(public_ip, q)
    data = None
    with contextlib.suppress(Exception):
        j = await asyncio.to_thread(http_json, f"https://ipwho.is/{ip}", None, 8)
        if j.get("success"):
            c = j.get("connection") or {}
            data = {"ip": ip, "lat": j["latitude"], "lon": j["longitude"], "city": j.get("city"), "region": j.get("region"), "country": j.get("country"),
                    "cc": j.get("country_code"), "continent": j.get("continent"), "org": c.get("org") or c.get("isp"), "asn": c.get("asn"),
                    "tz": (j.get("timezone") or {}).get("id"), "type": j.get("type")}
    if not data:
        try:
            j = await asyncio.to_thread(http_json, f"https://ipapi.co/{ip}/json/", None, 8)
            if j.get("latitude") is None:
                raise ValueError(j.get("reason", "нет данных"))
            data = {"ip": ip, "lat": j["latitude"], "lon": j["longitude"], "city": j.get("city"), "region": j.get("region"), "country": j.get("country_name"),
                    "cc": j.get("country_code"), "continent": j.get("continent_code"), "org": j.get("org"), "asn": j.get("asn"), "tz": j.get("timezone"), "type": None}
        except Exception as e:
            raise HTTPException(502, f"Службы геолокации не ответили: {e}")
    with contextlib.suppress(Exception):
        data["ptr"] = (await asyncio.wait_for(asyncio.to_thread(socket.gethostbyaddr, ip), 2.5))[0]
    return data


def _parse_target(raw: str):
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urllib.parse.urlparse(raw)
        port = p.port
    except ValueError:
        raise HTTPException(400, "Некорректный адрес")
    if p.scheme not in ("http", "https") or not p.hostname or not HOST_RE.match(p.hostname):
        raise HTTPException(400, "Некорректный адрес")
    path = (p.path or "/") + (("?" + p.query) if p.query else "")
    if re.search(r"[\s\x00-\x1f\x7f]", path):
        raise HTTPException(400, "Недопустимые символы в адресе")
    return p.scheme, p.hostname, port or (443 if p.scheme == "https" else 80), path


def _fetch(scheme, host, port, path, method="GET", maxb=65536):
    ip = public_ip(host)
    sock = socket.create_connection((ip, port), timeout=6)
    try:
        if scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        sock.settimeout(6)
        sock.sendall(f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {UA}\r\nAccept: */*\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n".encode())
        buf = b""
        while len(buf) < maxb:
            chunk = sock.recv(8192)
            if not chunk:
                break
            buf += chunk
            if method == "HEAD" and b"\r\n\r\n" in buf:
                break
    finally:
        sock.close()
    head, _, body = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    hl = [(k.strip().lower(), v.strip()) for k, _, v in (ln.partition(":") for ln in lines[1:]) if k]
    return lines[0], hl, body


class TargetBody(BaseModel):
    url: str = Field(max_length=300)


async def fetch_or_502(*a, **kw):
    try:
        return await asyncio.to_thread(_fetch, *a, **kw)
    except HTTPException:
        raise
    except (OSError, ssl.SSLError) as e:
        raise HTTPException(502, f"Не удалось подключиться: {e}")


@cyber.post("/headers")
async def c_headers(b: TargetBody, u: User = Depends(cur_user)):
    rate(u, "web", 20)
    sc, host, port, path = _parse_target(b.url)
    status, hl, _ = await fetch_or_502(sc, host, port, path, "HEAD")
    h = dict(hl)
    spec = [("strict-transport-security", "HSTS"), ("content-security-policy", "CSP"), ("x-frame-options", "Clickjacking"), ("x-content-type-options", "nosniff"),
            ("referrer-policy", "Referrer-Policy"), ("permissions-policy", "Permissions-Policy"), ("cross-origin-opener-policy", "COOP")]
    checks = [{"name": n, "present": k in h, "value": h.get(k, "")} for k, n in spec]
    leaks = [f"{k}: {h[k]}" for k in ("server", "x-powered-by", "x-aspnet-version", "x-generator") if k in h]
    return {"final": f"{sc}://{host}{path}", "status": status, "checks": checks, "leaks": leaks, "score": sum(c["present"] for c in checks)}


@cyber.post("/webrecon")
async def c_webrecon(b: TargetBody, u: User = Depends(cur_user)):
    rate(u, "web", 20)
    sc, host, port, _ = _parse_target(b.url)
    status, hl, body = await fetch_or_502(sc, host, port, "/", "GET", 120_000)
    html = body.decode("utf-8", "replace")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    gen = re.search(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', html, re.I)
    cookies = []
    for k, v in hl:
        if k == "set-cookie":
            low = v.lower()
            cookies.append({"name": v.split("=")[0], "secure": "secure" in low, "httponly": "httponly" in low, "samesite": (re.search(r"samesite=(\w+)", low) or [None, None])[1]})
    tech = [f"{k}: {v}" for k, v in hl if k in ("server", "x-powered-by", "x-generator", "via", "x-aspnet-version")]
    if gen:
        tech.append("generator: " + gen.group(1))
    for sig, nm in (("wp-content", "WordPress"), ("/_next/", "Next.js"), ("ng-version", "Angular"), ("data-reactroot", "React"), ("cdn.shopify", "Shopify"), ("Drupal", "Drupal")):
        if sig in html:
            tech.append("признак: " + nm)
    found = {}
    for pth in ("/robots.txt", "/.well-known/security.txt", "/sitemap.xml"):
        try:
            st, _, bd = await asyncio.to_thread(_fetch, sc, host, port, pth, "GET", 3000)
            found[pth] = {"status": st.split(" ", 1)[-1][:30], "sample": bd.decode("utf-8", "replace")[:300] if " 200" in st else ""}
        except Exception:
            found[pth] = {"status": "ошибка", "sample": ""}
    return {"host": host, "status": status, "title": title.group(1).strip()[:120] if title else None, "tech": tech, "cookies": cookies, "files": found}


def _tls(host, port, ver):
    ip = public_ip(host)
    ctx = ssl.create_default_context()
    if ver:
        ctx.minimum_version = ctx.maximum_version = ver
    with socket.create_connection((ip, port), timeout=6) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
        return s.getpeercert(), s.version(), s.cipher()[0]


@cyber.post("/tls")
async def c_tls(b: TargetBody, u: User = Depends(cur_user)):
    rate(u, "web", 20)
    _, host, port, _p = _parse_target(b.url)
    port = 443 if port == 80 else port
    try:
        cert, ver, cipher = await asyncio.to_thread(_tls, host, port, None)
    except HTTPException:
        raise
    except ssl.SSLCertVerificationError as e:
        return {"valid": False, "error": e.verify_message}
    except (OSError, ssl.SSLError) as e:
        raise HTTPException(502, f"Не удалось подключиться: {e}")
    sup = {}
    for name, v in (("TLS 1.2", ssl.TLSVersion.TLSv1_2), ("TLS 1.3", ssl.TLSVersion.TLSv1_3)):
        try:
            await asyncio.to_thread(_tls, host, port, v)
            sup[name] = True
        except Exception:
            sup[name] = False
    end = ssl.cert_time_to_seconds(cert["notAfter"])
    nm = lambda t: ", ".join(v for x in t for _, v in x)
    return {"valid": True, "subject": nm(cert["subject"]), "issuer": nm(cert["issuer"]), "not_before": cert["notBefore"], "not_after": cert["notAfter"],
            "days_left": int((end - time.time()) // 86400), "protocol": ver, "cipher": cipher, "supported": sup, "san": [v for _, v in cert.get("subjectAltName", [])]}


@cyber.get("/cve")
async def c_cve(q: str, u: User = Depends(cur_user)):
    rate(u, "cve", 10)
    q = q.strip()[:80]
    if not q:
        raise HTTPException(400, "Введите CVE-ID или ключевые слова (например: openssl 3.0)")
    key = "cveId=" + q.upper() if re.fullmatch(r"(?i)cve-\d{4}-\d{4,}", q) else "keywordSearch=" + urllib.parse.quote(q)
    try:
        j = await asyncio.to_thread(http_json, f"https://services.nvd.nist.gov/rest/json/cves/2.0?{key}&resultsPerPage=12", None, 25)
    except Exception as e:
        raise HTTPException(502, f"NVD недоступен (лимит запросов?): {e}")
    rows = []
    for it in j.get("vulnerabilities", []):
        c = it["cve"]
        m = next((c.get("metrics", {}).get(k)[0] for k in ("cvssMetricV31", "cvssMetricV40", "cvssMetricV30", "cvssMetricV2") if c.get("metrics", {}).get(k)), None)
        cv = (m or {}).get("cvssData", {})
        rows.append({"id": c["id"], "published": c.get("published", "")[:10], "score": cv.get("baseScore"), "sev": cv.get("baseSeverity") or (m or {}).get("baseSeverity"),
                     "desc": next((d["value"] for d in c.get("descriptions", []) if d["lang"] == "en"), "")[:300]})
    return {"total": j.get("totalResults", 0), "rows": rows}


@cyber.get("/pwned")
async def c_pwned(prefix: str, u: User = Depends(cur_user)):
    rate(u, "pwned", 60)
    if not re.fullmatch(r"[0-9A-Fa-f]{5}", prefix):
        raise HTTPException(400, "нужны 5 hex-символов")

    def go():
        req = urllib.request.Request("https://api.pwnedpasswords.com/range/" + prefix.upper(), headers={"User-Agent": UA, "Add-Padding": "true"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.read().decode()
    try:
        return {"range": await asyncio.to_thread(go)}
    except Exception as e:
        raise HTTPException(502, f"HIBP недоступен: {e}")


class TextBody(BaseModel):
    text: str = Field(max_length=100_000)


@cyber.post("/hash")
def c_hash(b: TextBody, u: User = Depends(cur_user)):
    data = b.text.encode()
    return {n: hashlib.new(n, data).hexdigest() for n in ("md5", "sha1", "sha256", "sha512", "sha3_256", "blake2b")}


@cyber.get("/cidr")
def c_cidr(net: str, u: User = Depends(cur_user)):
    try:
        n = ipaddress.ip_network(net.strip(), strict=False)
    except ValueError:
        raise HTTPException(400, "Некорректная сеть, пример: 192.168.1.0/24")
    return {"network": str(n), "netmask": str(n.netmask), "wildcard": str(n.hostmask), "first": str(n[0]), "last": str(n[-1]),
            "broadcast": str(n.broadcast_address) if n.version == 4 else None, "addresses": n.num_addresses, "private": n.is_private, "version": n.version}


# --- только владелец: сканирование и аудит самой машины
class ScanBody(BaseModel):
    host: str = Field(max_length=253)
    ports: str = Field("top", max_length=200)
    confirm_owner: bool = False


def parse_ports(spec: str):
    spec = spec.strip().lower()
    if spec in ("", "top"):
        return TOP_PORTS
    out = set()
    for part in re.split(r"[ ,]+", spec):
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if not (1 <= lo <= hi <= 65535) or hi - lo > 2048:
            raise ValueError
        out.update(range(lo, hi + 1))
    if not out or len(out) > 4096:
        raise ValueError
    return sorted(out)


async def probe(ip, port, sem):
    async with sem:
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(ip, port), 1.2)
        except Exception:
            return None
        banner = ""
        try:
            if port in (80, 8000, 8008, 8080, 8081, 8888, 3000, 5000, 9000):
                w.write(b"HEAD / HTTP/1.0\r\n\r\n")
                await w.drain()
            data = await asyncio.wait_for(r.read(200), 0.8)
            banner = re.sub(r"[^\x20-\x7e]+", " ", data.decode("latin-1")).strip()[:90]
        except Exception:
            pass
        finally:
            w.close()
        try:
            svc = socket.getservbyport(port)
        except OSError:
            svc = RISKY.get(port, "?")
        return {"port": port, "service": svc, "banner": banner, "risky": port in RISKY}


@cyber.post("/portscan")
async def c_portscan(b: ScanBody, u: User = Depends(admin_only)):
    if not b.confirm_owner:
        raise HTTPException(400, "Подтвердите, что хост ваш или есть письменное разрешение")
    host = b.host.strip()
    if not HOST_RE.match(host):
        raise HTTPException(400, "Некорректный хост")
    try:
        ports = parse_ports(b.ports)
    except ValueError:
        raise HTTPException(400, "Порты: top, 22,80,443 или диапазон 1-1024 (до 2048 портов в диапазоне)")
    try:
        ip = (await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM))[0][4][0]
    except socket.gaierror as e:
        raise HTTPException(404, f"Не разрешается: {e}")
    t0, sem = time.time(), asyncio.Semaphore(300)
    res = [r for r in await asyncio.gather(*(probe(ip, p, sem) for p in ports)) if r]
    return {"host": host, "ip": ip, "scanned": len(ports), "open": sorted(res, key=lambda r: r["port"]), "sec": round(time.time() - t0, 1)}


@cyber.post("/lan")
async def c_lan(u: User = Depends(admin_only)):
    import psutil
    ip = SERVER_INFO.get("ip")
    if not ip or not ipaddress.ip_address(ip).is_private:
        raise HTTPException(400, "Не нашёл частный адрес этой машины (в облаке LAN недоступна — запусти CYBERDECK на ноутбуке)")
    net = ipaddress.ip_network(ip + "/24", strict=False)
    ports, sem = [22, 53, 80, 135, 139, 443, 445, 3389, 5900, 8080, 62078], asyncio.Semaphore(500)

    async def one(h):
        async with sem:
            op = []
            for p in ports:
                try:
                    _, w = await asyncio.wait_for(asyncio.open_connection(str(h), p), 0.35)
                    w.close()
                    op.append(p)
                except Exception:
                    pass
            return {"ip": str(h), "ports": op} if op else None

    hosts = [r for r in await asyncio.gather(*(one(h) for h in net.hosts())) if r]
    for h in hosts:
        with contextlib.suppress(Exception):
            h["name"] = (await asyncio.wait_for(asyncio.to_thread(socket.gethostbyaddr, h["ip"]), 1.0))[0]
    return {"net": str(net), "me": ip, "hosts": hosts}


def _pname(pid):
    import psutil
    try:
        return psutil.Process(pid).name() if pid else "?"
    except Exception:
        return "?"


def _conns():
    import psutil
    try:
        return psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):
        raise HTTPException(403, "Нужны права администратора ОС, чтобы увидеть все сокеты")


@cyber.get("/listening")
def c_listening(u: User = Depends(admin_only)):
    import psutil
    rows = [{"addr": f"{c.laddr.ip}:{c.laddr.port}", "port": c.laddr.port, "pid": c.pid, "name": _pname(c.pid), "exposed": c.laddr.ip in ("0.0.0.0", "::"),
             "risk": RISKY.get(c.laddr.port)} for c in _conns() if c.status == psutil.CONN_LISTEN]
    rows.sort(key=lambda r: r["port"])
    return {"rows": rows}


@cyber.get("/connections")
def c_connections(u: User = Depends(admin_only)):
    import psutil
    rows = [{"local": f"{c.laddr.ip}:{c.laddr.port}", "remote": f"{c.raddr.ip}:{c.raddr.port}", "pid": c.pid, "name": _pname(c.pid)}
            for c in _conns() if c.status == psutil.CONN_ESTABLISHED and c.raddr]
    return {"rows": rows[:200]}


app.include_router(cyber, dependencies=[Depends(cur_user)])
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
