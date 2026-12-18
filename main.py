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
import urllib.error
import html as htmlmod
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
PRO_SHELL = os.environ.get("CYBERDECK_PRO_SHELL", "0") == "1"
PRO_EMAILS = {e.strip().lower() for e in (os.environ.get("CYBERDECK_PRO_EMAILS") or "").split(",") if e.strip()}
TG_TOKEN = (os.environ.get("TG_BOT_TOKEN") or "").strip()
TG_ADMIN = str(os.environ.get("TG_ADMIN_CHAT_ID") or "").strip()
TG_CHANNEL = (os.environ.get("TG_REVIEWS_CHANNEL") or "").strip()
CRYPTO_TOKEN = (os.environ.get("CRYPTOBOT_TOKEN") or "").strip()
CRYPTO_BASE = "https://testnet-pay.crypt.bot/api" if os.environ.get("CRYPTOBOT_TESTNET") == "1" else "https://pay.crypt.bot/api"
PRICE_USDT = float(os.environ.get("PRO_PRICE_USDT", "5"))
PRO_DAYS = int(os.environ.get("PRO_DAYS", "30"))
PRICE_TEXT = os.environ.get("PRO_PRICE_TEXT") or f"{PRICE_USDT:g} USDT / {PRO_DAYS} дн."
PAY_REQ = (os.environ.get("PAY_REQUISITES") or "").replace("\\n", "\n").strip()
PUBLIC_URL = (os.environ.get("CYBERDECK_PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")

_db_lock = threading.RLock()


def jload(name, default):
    try:
        return json.loads((DATA / name).read_text("utf-8"))
    except Exception:
        return default


def jsave(name, obj):
    with _db_lock:
        tmp = DATA / (name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(DATA / name)


PRO, PAYMENTS, VERIFIED, LINKS = jload("pro.json", {}), jload("payments.json", {}), jload("verified.json", {}), jload("agents.json", {})


def is_pro_sub(sub: str, email: str = "") -> bool:
    if email and email.lower() in PRO_EMAILS:
        return True
    e = PRO.get(sub)
    return bool(e) and (e.get("until", 0) == 0 or e["until"] > time.time())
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
    pro: bool = False

    @property
    def shell(self) -> bool:
        return self.admin or PUBLIC_SHELL or (self.pro and PRO_SHELL)


def upsert_user(info: dict):
    with _db_lock:
        db = jload("users.json", {})
        new = info["sub"] not in db
        rec = db.get(info["sub"], {"created": int(time.time())})
        rec.update(email=info["email"], gname=info["name"], picture=info["picture"], last=int(time.time()))
        db[info["sub"]] = rec
        jsave("users.json", db)
        return new, rec.get("custom_name") or info["name"]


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
        return User(p["s"], p["e"], p["n"], p.get("p", ""), is_admin(p["e"], p["s"]), is_pro_sub(p["s"], p["e"]))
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
    if len(RL[k]) >= (n * 3 if (u.pro or u.admin) else n):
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
    tg_task = await tg_setup()
    yield
    task.cancel()
    if tg_task:
        tg_task.cancel()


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
    new, disp = upsert_user(info)
    set_session(response, request, {"s": info["sub"], "e": info["email"], "n": disp, "p": info["picture"]})
    return {"ok": True, "new": new, "name": disp}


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
    return {"ok": True, "name": u.name, "email": u.email, "picture": u.picture, "admin": u.admin, "shell": u.shell, "cloud": CLOUD,
            "pro": u.pro or u.admin, "pro_until": PRO.get(u.sub, {}).get("until"), "agent_linked": u.sub in LINKS}


@app.get("/api/sysinfo")
def sysinfo(u: User = Depends(cur_user)):
    return {**SERVER_INFO, "root": user_root(u).name if u.sub != "local" else str(WORKSPACE)}


# ----------------------------------------------------------------- агент ноутбука
def agent_token(sub: str) -> str:
    return f"ag1.{b64u(sub.encode())}.{sign('agent|' + sub)}"


@app.get("/api/agent/token")
def get_agent_token(u: User = Depends(cur_user)):
    return {"token": agent_token(u.sub), "online": u.sub in AGENTS and time.time() - AGENTS[u.sub]["ts"] < 6, "linked": u.sub in LINKS, "last": LINKS.get(u.sub, {}).get("last")}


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
    now, lk = time.time(), LINKS.get(sub)
    if not lk or now - lk.get("last", 0) > 60:
        LINKS[sub] = {"info": AGENTS[sub]["info"], "last": now, "since": lk.get("since", now) if lk else now}
        jsave("agents.json", LINKS)
    return {"ok": True}


def agent_sub(token: str):
    try:
        _, b, sig = token.split(".")
        sub = unb64u(b).decode()
        return sub if hmac.compare_digest(sig, sign("agent|" + sub)) else None
    except Exception:
        return None


def base_url(request: Request) -> str:
    if PUBLIC_URL:
        return PUBLIC_URL
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto}://{request.headers.get('x-forwarded-host') or request.headers.get('host')}"


def agent_script(kind: str, request: Request, token: str) -> str:
    if not agent_sub(token):
        raise HTTPException(403, "bad token")
    t = BASE / "agent_tpl"
    ext = "ps1" if kind == "ps1" else "sh"
    agent = (t / f"agent.{ext}").read_text("utf-8").strip("\n")
    return (t / f"install.{ext}").read_text("utf-8").replace("@@URL@@", base_url(request)).replace("@@TOKEN@@", token).replace("@@AGENT@@", agent)


@app.get("/agent/install.ps1")
def agent_install_ps1(request: Request, token: str):
    return Response(agent_script("ps1", request, token), media_type="text/plain; charset=utf-8")


@app.get("/agent/install.sh")
def agent_install_sh(request: Request, token: str):
    return Response(agent_script("sh", request, token), media_type="text/plain; charset=utf-8")


@app.get("/api/agent/installer")
def agent_installer(request: Request, os: str = "win", u: User = Depends(cur_user)):
    tok, url = agent_token(u.sub), base_url(request)
    if os == "win":
        body = ("@echo off\r\ntitle CYBERDECK - подключение устройства\r\nchcp 65001 >nul\r\n"
                f"powershell -NoProfile -ExecutionPolicy Bypass -Command \"[Net.ServicePointManager]::SecurityProtocol='Tls12'; iex (iwr -UseBasicParsing '{url}/agent/install.ps1?token={tok}').Content\"\r\n"
                "echo.\r\npause\r\n")
        name = "cyberdeck-connect.bat"
    else:
        body = f"#!/bin/sh\ncurl -fsSL '{url}/agent/install.sh?token={tok}' | sh\n"
        name = "cyberdeck-connect.sh"
    return Response(body, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ----------------------------------------------------------------- websockets
TERMS: dict = {}


@app.websocket("/ws/term")
async def ws_term(ws: WebSocket):
    u = ws_user(ws)
    if not u or not u.shell:
        await ws.close(code=4401)
        return
    if TERMS.get(u.sub, 0) >= (12 if u.admin else 6 if u.pro else 3):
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
                await ws.send_json({**s, "source": src, "info": info, "cloud": CLOUD, "agent_linked": u.sub in LINKS, "agent_last": LINKS.get(u.sub, {}).get("last")})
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


def parse_ports(spec: str, maxn: int = 4096, maxr: int = 2048):
    spec = spec.strip().lower()
    if spec in ("", "top"):
        return TOP_PORTS
    out = set()
    for part in re.split(r"[ ,]+", spec):
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if not (1 <= lo <= hi <= 65535) or hi - lo > maxr:
            raise ValueError
        out.update(range(lo, hi + 1))
    if not out or len(out) > maxn:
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


# ================================================================= TELEGRAM-БОТ + ОПЛАТА + ОТЗЫВЫ + PRO
TG_PATH = sign("tg")[:32]


def tg_call(method, data=None, photo=None, timeout=25):
    if not TG_TOKEN:
        raise RuntimeError("TG_BOT_TOKEN не задан")
    url = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
    if photo:
        b = "----cd" + secrets.token_hex(8)
        parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in (data or {}).items()]
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="receipt.{photo[2]}"\r\nContent-Type: {photo[1]}\r\n\r\n'.encode() + photo[0] + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        body, ctype = b"".join(parts), f"multipart/form-data; boundary={b}"
    else:
        body, ctype = json.dumps(data or {}).encode(), "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers={"Content-Type": ctype}), timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Telegram: {e.read()[:200]!r}")


def bot_ready() -> bool:
    return bool(TG_TOKEN and TG_ADMIN)


def grant_pro(sub: str, days: int):
    with _db_lock:
        if days <= 0:
            PRO[sub] = {"until": 0}
        elif not (sub in PRO and PRO[sub].get("until") == 0):
            base = max(time.time(), PRO.get(sub, {}).get("until", 0))
            PRO[sub] = {"until": int(base + days * 86400)}
        jsave("pro.json", PRO)


def find_sub(email: str):
    for sub, rec in jload("users.json", {}).items():
        if rec.get("email", "").lower() == email.lower():
            return sub
    return None


def pay_buttons(pid):
    return {"inline_keyboard": [[{"text": "✅ Одобрить", "callback_data": "ok:" + pid}, {"text": "❌ Отказ", "callback_data": "no:" + pid}]]}


def pay_caption(p, pid):
    return (f"💳 <b>Заявка на PRO #{pid}</b>\n👤 {htmlmod.escape(p['name'])}\n✉️ {htmlmod.escape(p['email'])}\n💰 {htmlmod.escape(PRICE_TEXT)}"
            + (f"\n📝 {htmlmod.escape(p['note'])}" if p.get("note") else ""))


async def tg_update(u: dict):
    try:
        if "callback_query" in u:
            cq = u["callback_query"]
            if str(cq["from"]["id"]) != TG_ADMIN:
                await asyncio.to_thread(tg_call, "answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Нет доступа"})
                return
            act, _, pid = (cq.get("data") or "").partition(":")
            p = PAYMENTS.get(pid)
            if not p or p["status"] != "pending":
                await asyncio.to_thread(tg_call, "answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Уже обработано"})
                return
            ok = act == "ok"
            if ok:
                grant_pro(p["sub"], PRO_DAYS)
            p["status"], p["done"] = ("approved" if ok else "rejected"), int(time.time())
            jsave("payments.json", PAYMENTS)
            tag = "✅ ОДОБРЕНО — PRO выдан" if ok else "❌ ОТКЛОНЕНО"
            await asyncio.to_thread(tg_call, "answerCallbackQuery", {"callback_query_id": cq["id"], "text": tag})
            m = cq["message"]
            await asyncio.to_thread(tg_call, "editMessageCaption" if m.get("photo") else "editMessageText",
                                    {"chat_id": m["chat"]["id"], "message_id": m["message_id"], "parse_mode": "HTML",
                                     ("caption" if m.get("photo") else "text"): pay_caption(p, pid) + "\n\n<b>" + tag + "</b>", "reply_markup": {"inline_keyboard": []}})
            return
        m = u.get("message")
        if not m or str(m.get("from", {}).get("id")) != TG_ADMIN:
            return
        cid, parts = m["chat"]["id"], (m.get("text") or "").split()
        send = lambda t: asyncio.to_thread(tg_call, "sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML"})
        cmd = parts[0].split("@")[0].lower() if parts else ""
        if cmd in ("/start", "/help"):
            await send("🛡 <b>CYBERDECK admin-bot</b>\nСюда приходят заявки на оплату PRO (с кнопками), пожелания и отзывы.\n\n/pending — заявки на проверке\n/grant email [дней] — выдать PRO (0 = навсегда)\n/revoke email — забрать PRO\n/stats — пользователи и PRO")
        elif cmd == "/pending":
            pend = [(k, v) for k, v in PAYMENTS.items() if v["status"] == "pending" and v.get("file_id")]
            if not pend:
                await send("Заявок на проверке нет ✅")
            for k, v in pend:
                await asyncio.to_thread(tg_call, "sendPhoto", {"chat_id": cid, "photo": v["file_id"], "caption": pay_caption(v, k), "parse_mode": "HTML", "reply_markup": pay_buttons(k)})
        elif cmd == "/grant" and len(parts) >= 2:
            sub = find_sub(parts[1])
            if not sub:
                await send("Пользователь не найден (он должен хоть раз войти).")
            else:
                d = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else PRO_DAYS
                grant_pro(sub, d)
                await send(f"✅ PRO выдан: {htmlmod.escape(parts[1])} ({'навсегда' if d <= 0 else str(d) + ' дн.'})")
        elif cmd == "/revoke" and len(parts) >= 2:
            sub = find_sub(parts[1])
            if sub in PRO:
                PRO.pop(sub)
                jsave("pro.json", PRO)
            await send("PRO отозван." if sub else "Не найден.")
        elif cmd == "/stats":
            us = jload("users.json", {})
            await send(f"👥 Пользователей: {len(us)}\n⭐ PRO активных: {sum(1 for s in PRO if is_pro_sub(s, ''))}\n🕓 Заявок на проверке: {sum(1 for v in PAYMENTS.values() if v['status'] == 'pending')}")
    except Exception as e:
        print("tg_update error:", e, flush=True)


async def tg_poll():
    off = 0
    with contextlib.suppress(Exception):
        await asyncio.to_thread(tg_call, "deleteWebhook", {})
    while True:
        try:
            r = await asyncio.to_thread(tg_call, "getUpdates", {"offset": off, "timeout": 25, "allowed_updates": ["message", "callback_query"]}, None, 40)
            for upd in r.get("result", []):
                off = upd["update_id"] + 1
                await tg_update(upd)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(5)


async def tg_setup():
    if not bot_ready():
        return None
    if PUBLIC_URL.startswith("https://"):
        try:
            await asyncio.to_thread(tg_call, "setWebhook", {"url": f"{PUBLIC_URL}/api/tg/webhook/{TG_PATH}", "secret_token": TG_PATH, "allowed_updates": ["message", "callback_query"]})
            print("Telegram webhook set", flush=True)
            return None
        except Exception as e:
            print("setWebhook failed, polling:", e, flush=True)
    return asyncio.create_task(tg_poll())


@app.post("/api/tg/webhook/{p}")
async def tg_hook(p: str, request: Request):
    if not hmac.compare_digest(p, TG_PATH) or request.headers.get("x-telegram-bot-api-secret-token") != TG_PATH:
        raise HTTPException(404)
    asyncio.create_task(tg_update(await request.json()))
    return {"ok": True}


@app.get("/api/pay/info")
def pay_info(u: User = Depends(cur_user)):
    return {"price_text": PRICE_TEXT, "usdt": PRICE_USDT, "days": PRO_DAYS, "requisites": PAY_REQ, "manual": bool(PAY_REQ and bot_ready()), "crypto": bool(CRYPTO_TOKEN),
            "pro": u.pro, "until": PRO.get(u.sub, {}).get("until"), "admin": u.admin}


class ManualBody(BaseModel):
    image: str = Field(max_length=8_000_000)
    note: str = Field("", max_length=300)


@app.post("/api/pay/manual")
async def pay_manual(b: ManualBody, u: User = Depends(cur_user)):
    if not (PAY_REQ and bot_ready()):
        raise HTTPException(503, "Ручная оплата не настроена владельцем")
    m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", b.image, re.S)
    if not m:
        raise HTTPException(400, "Нужен скриншот чека (png/jpg/webp)")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except Exception:
        raise HTTPException(400, "Файл повреждён")
    if not 500 < len(raw) <= 5_000_000:
        raise HTTPException(400, "Размер чека до 5 МБ")
    if any(v["sub"] == u.sub and v["status"] == "pending" and v["method"] == "manual" for v in PAYMENTS.values()):
        raise HTTPException(400, "У вас уже есть заявка на проверке — дождитесь решения")
    rate(u, "payreq", 5, 86400)
    pid = secrets.token_hex(4)
    p = {"sub": u.sub, "email": u.email, "name": u.name, "method": "manual", "status": "pending", "ts": int(time.time()), "note": b.note.strip()}
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    try:
        r = await asyncio.to_thread(tg_call, "sendPhoto", {"chat_id": TG_ADMIN, "caption": pay_caption(p, pid), "parse_mode": "HTML", "reply_markup": json.dumps(pay_buttons(pid))},
                                    (raw, "image/" + ("jpeg" if ext == "jpg" else ext), ext))
    except Exception as e:
        raise HTTPException(502, f"Не удалось отправить заявку админу: {e}")
    p["file_id"] = r["result"]["photo"][-1]["file_id"]
    PAYMENTS[pid] = p
    jsave("payments.json", PAYMENTS)
    return {"ok": True, "id": pid}


def crypto_call(method, params, post=False):
    q = f"{CRYPTO_BASE}/{method}" + ("" if post else "?" + urllib.parse.urlencode(params))
    req = urllib.request.Request(q, data=json.dumps(params).encode() if post else None, headers={"Crypto-Pay-API-Token": CRYPTO_TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(e.read()[:200].decode("utf-8", "replace"))
    if not j.get("ok"):
        raise RuntimeError(str(j.get("error")))
    return j["result"]


@app.post("/api/pay/crypto/create")
async def pay_crypto_create(u: User = Depends(cur_user)):
    if not CRYPTO_TOKEN:
        raise HTTPException(503, "CryptoBot не настроен владельцем")
    rate(u, "cryptoinv", 6, 3600)
    pid = secrets.token_hex(4)
    try:
        inv = await asyncio.to_thread(crypto_call, "createInvoice", {"asset": "USDT", "amount": f"{PRICE_USDT:g}", "description": "CYBERDECK PRO", "payload": pid, "expires_in": 3600}, True)
    except Exception as e:
        raise HTTPException(502, f"CryptoBot: {e}")
    PAYMENTS[pid] = {"sub": u.sub, "email": u.email, "name": u.name, "method": "crypto", "status": "pending", "ts": int(time.time()), "invoice": inv["invoice_id"]}
    jsave("payments.json", PAYMENTS)
    return {"id": pid, "url": inv.get("bot_invoice_url") or inv.get("pay_url")}


@app.get("/api/pay/crypto/status")
async def pay_crypto_status(id: str, u: User = Depends(cur_user)):
    p = PAYMENTS.get(id)
    if not p or p["sub"] != u.sub or p["method"] != "crypto":
        raise HTTPException(404, "Счёт не найден")
    if p["status"] == "pending":
        try:
            res = await asyncio.to_thread(crypto_call, "getInvoices", {"invoice_ids": str(p["invoice"])})
            items = res.get("items", []) if isinstance(res, dict) else res
            st = items[0]["status"] if items else "?"
        except Exception:
            st = "?"
        if st == "paid":
            grant_pro(u.sub, PRO_DAYS)
            p["status"], p["done"] = "approved", int(time.time())
            jsave("payments.json", PAYMENTS)
            if bot_ready():
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(tg_call, "sendMessage", {"chat_id": TG_ADMIN, "parse_mode": "HTML", "text": f"💰 CryptoBot: оплачен PRO #{id}\n{htmlmod.escape(u.name)} · {htmlmod.escape(u.email)}"})
        elif st in ("expired",):
            p["status"] = "expired"
            jsave("payments.json", PAYMENTS)
    return {"status": p["status"], "pro": is_pro_sub(u.sub, u.email)}


class FbBody(BaseModel):
    kind: str = Field(pattern="^(review|idea)$")
    text: str = Field(min_length=5, max_length=1000)
    rating: int = Field(0, ge=0, le=5)


@app.post("/api/feedback")
async def feedback(b: FbBody, u: User = Depends(cur_user)):
    rate(u, "fb", 3, 3600)
    text, name = htmlmod.escape(b.text.strip()), htmlmod.escape(u.name)
    with open(DATA / "feedback.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": int(time.time()), "kind": b.kind, "email": u.email, "name": u.name, "rating": b.rating, "text": b.text}, ensure_ascii=False) + "\n")
    sent = False
    if TG_TOKEN:
        try:
            if b.kind == "review" and TG_CHANNEL:
                stars = ("⭐" * b.rating + "\n") if b.rating else ""
                await asyncio.to_thread(tg_call, "sendMessage", {"chat_id": TG_CHANNEL, "parse_mode": "HTML", "text": f"💬 <b>Отзыв о CYBERDECK</b>\n{stars}\n{text}\n\n— {name}"})
                sent = True
            elif b.kind == "idea" and TG_ADMIN:
                await asyncio.to_thread(tg_call, "sendMessage", {"chat_id": TG_ADMIN, "parse_mode": "HTML", "text": f"💡 <b>Пожелание по улучшению</b>\n👤 {name} · {htmlmod.escape(u.email)}{' ⭐PRO' if u.pro else ''}\n\n{text}"})
                sent = True
        except Exception as e:
            print("feedback tg error:", e, flush=True)
    return {"ok": True, "sent": sent}


# ----------------------------------------------------------------- PRO: глубокий аудит (только по проверенным доменам)
pro = APIRouter(prefix="/api/pro")


def pro_user(u: User = Depends(cur_user)) -> User:
    if not (u.pro or u.admin):
        raise HTTPException(402, "Нужен тариф PRO")
    return u


def doh(name, t, do=False):
    try:
        return http_json(f"https://dns.google/resolve?name={urllib.parse.quote(name)}&type={t}" + ("&do=1" if do else ""), timeout=8)
    except Exception:
        return {}


def txts(name):
    return [re.sub(r'"\s*"', "", a["data"]).strip('"') for a in doh(name, "TXT").get("Answer", []) if a.get("type") == 16]


def vtoken(sub, domain):
    return sign(f"verify|{sub}|{domain}")[:24]


def is_verified(u: User, host: str) -> bool:
    host = host.lower()
    return u.admin or any(v.get("verified") and (host == d or host.endswith("." + d)) for d, v in VERIFIED.get(u.sub, {}).items())


class DomBody(BaseModel):
    domain: str = Field(max_length=253)


@pro.post("/domain/start")
async def p_dom_start(b: DomBody, u: User = Depends(pro_user)):
    d = clean_domain(b.domain)
    tok = vtoken(u.sub, d)
    VERIFIED.setdefault(u.sub, {}).setdefault(d, {"verified": False, "ts": int(time.time())})
    jsave("verified.json", VERIFIED)
    return {"domain": d, "token": tok, "dns": f"cyberdeck-verify={tok}", "file": "/.well-known/cyberdeck-verify.txt"}


@pro.post("/domain/check")
async def p_dom_check(b: DomBody, u: User = Depends(pro_user)):
    d = clean_domain(b.domain)
    tok = vtoken(u.sub, d)
    recs = await asyncio.gather(asyncio.to_thread(txts, d), asyncio.to_thread(txts, "_cyberdeck." + d))
    ok = any(tok in t for r in recs for t in r)
    if ok:
        VERIFIED.setdefault(u.sub, {})[d] = {"verified": True, "ts": int(time.time())}
        jsave("verified.json", VERIFIED)
    return {"domain": d, "verified": ok}


@pro.get("/domains")
def p_domains(u: User = Depends(pro_user)):
    return {"domains": [{"domain": d, "verified": v.get("verified", False), "token": vtoken(u.sub, d)} for d, v in VERIFIED.get(u.sub, {}).items()]}


class DeepBody(BaseModel):
    host: str = Field(max_length=253)
    ports: str = Field("top1000", max_length=120)
    cve: bool = True


TOP1000 = sorted(set(range(1, 1025)) | set(TOP_PORTS) | {1433, 1521, 2375, 2376, 3000, 3306, 4443, 5000, 5432, 5601, 5900, 6379, 8000, 8080, 8443, 8888, 9000, 9200, 27017})


def _nvd(product, version):
    j = http_json("https://services.nvd.nist.gov/rest/json/cves/2.0?keywordSearch=" + urllib.parse.quote(f"{product} {version}") + "&resultsPerPage=20", None, 20)
    rows = []
    for it in j.get("vulnerabilities", []):
        c = it["cve"]
        m = next((c.get("metrics", {}).get(k)[0] for k in ("cvssMetricV31", "cvssMetricV40", "cvssMetricV30", "cvssMetricV2") if c.get("metrics", {}).get(k)), None)
        cv = (m or {}).get("cvssData", {})
        rows.append({"id": c["id"], "score": cv.get("baseScore") or 0, "sev": cv.get("baseSeverity") or (m or {}).get("baseSeverity"),
                     "desc": next((d["value"] for d in c.get("descriptions", []) if d["lang"] == "en"), "")[:160]})
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows[:3]


@pro.post("/deepscan")
async def p_deepscan(b: DeepBody, u: User = Depends(pro_user)):
    host = b.host.strip().lower()
    if not DOMAIN_RE.match(host):
        raise HTTPException(400, "Нужен домен (проверенный), например srv.example.com")
    if not is_verified(u, host):
        raise HTTPException(403, "Домен не подтверждён. Сначала пройдите верификацию (карточка «Верификация домена»)")
    rate(u, "deepscan", 2, 120)
    ip = await asyncio.to_thread(public_ip, host)
    if not u.admin:  # доказательство контроля именно над ЭТИМ сервером: файл с токеном по HTTP
        root = next(d for d, v in VERIFIED[u.sub].items() if v.get("verified") and (host == d or host.endswith("." + d)))
        try:
            _, _, body = await asyncio.to_thread(_fetch, "http", host, 80, "/.well-known/cyberdeck-verify.txt", "GET", 600)
        except Exception:
            body = b""
        if vtoken(u.sub, root) not in body.decode("utf-8", "replace"):
            raise HTTPException(403, f"Для скана сервера положите файл http://{host}/.well-known/cyberdeck-verify.txt с содержимым: {vtoken(u.sub, root)}")
    spec = b.ports.strip().lower()
    try:
        ports = TOP1000 if spec in ("", "top1000") else parse_ports(spec, 10000, 10000)
    except ValueError:
        raise HTTPException(400, "Порты: top1000, 22,80,443 или диапазон до 10000 портов (1-10000)")
    t0, sem = time.time(), asyncio.Semaphore(200)
    res = sorted([r for r in await asyncio.gather(*(probe(ip, p, sem) for p in ports)) if r], key=lambda r: r["port"])
    cves = []
    if b.cve:
        seen = set()
        for r in res:
            mm = re.search(r"\b([A-Za-z][A-Za-z0-9.+_-]{2,24})[/_ -]v?(\d+\.\d+(?:\.\d+)?)", r["banner"] or "")
            if not mm or mm.group(1).lower() in ("http", "https", "ssh", "smtp") or mm.group(0) in seen or len(seen) >= 4:
                continue
            seen.add(mm.group(0))
            try:
                rows = await asyncio.to_thread(_nvd, mm.group(1), mm.group(2))
            except Exception:
                rows = []
            cves.append({"port": r["port"], "product": mm.group(1), "version": mm.group(2), "cves": rows})
            await asyncio.sleep(1.2)
    return {"host": host, "ip": ip, "scanned": len(ports), "open": res, "cves": cves, "sec": round(time.time() - t0, 1)}


EXPOSE = [("/.git/HEAD", "ref:", "КРИТИЧНО: открыт .git — утечка исходников"), ("/.env", "=", "КРИТИЧНО: открыт .env — возможны ключи и пароли"), ("/.svn/entries", "", "ВЫСОКО: открыт .svn"),
          ("/phpinfo.php", "phpinfo", "ВЫСОКО: phpinfo раскрывает конфигурацию"), ("/server-status", "Apache", "СРЕДНЕ: открыт server-status"), ("/actuator/env", "", "ВЫСОКО: Spring Actuator /env"),
          ("/actuator/health", "status", "ИНФО: Actuator health"), ("/swagger.json", "swagger", "СРЕДНЕ: открыта Swagger-схема API"), ("/openapi.json", "openapi", "СРЕДНЕ: открыта OpenAPI-схема"),
          ("/api/docs", "", "ИНФО: документация API"), ("/wp-login.php", "", "ИНФО: WordPress login"), ("/admin", "", "ИНФО: страница /admin"), ("/backup.zip", "", "ВЫСОКО: бэкап в корне"),
          ("/config.json", "", "СРЕДНЕ: открыт config.json"), ("/.DS_Store", "", "СРЕДНЕ: .DS_Store раскрывает структуру"), ("/crossdomain.xml", "", "ИНФО: crossdomain.xml"),
          ("/.well-known/security.txt", "Contact", "ОК: есть security.txt")]


@pro.post("/webaudit")
async def p_webaudit(b: TargetBody, u: User = Depends(pro_user)):
    sc, host, port, _ = _parse_target(b.url)
    if not is_verified(u, host):
        raise HTTPException(403, "Домен не подтверждён (карточка «Верификация домена»)")
    rate(u, "webaudit", 4, 120)
    sem = asyncio.Semaphore(6)

    async def chk(path, needle, msg):
        async with sem:
            try:
                st, _, body = await asyncio.to_thread(_fetch, sc, host, port, path, "GET", 800)
            except Exception:
                return None
        code = st.split(" ")[1] if " " in st else "?"
        if code != "200":
            return None
        if needle and needle.lower() not in body.decode("utf-8", "replace").lower():
            return None
        return {"path": path, "msg": msg}
    found = [r for r in await asyncio.gather(*(chk(*e) for e in EXPOSE)) if r]
    methods = []
    for mth in ("TRACE", "OPTIONS"):
        try:
            st, hl, _ = await asyncio.to_thread(_fetch, sc, host, port, "/", mth, 2000)
            methods.append({"method": mth, "status": st, "allow": dict(hl).get("allow", "")})
        except Exception:
            pass
    return {"host": host, "found": found, "methods": methods}


@pro.get("/mail")
async def p_mail(domain: str, u: User = Depends(pro_user)):
    d = clean_domain(domain)
    rate(u, "mail", 10)
    sel = ["default", "google", "selector1", "selector2", "k1", "k2", "mail", "dkim", "s1", "s2", "smtp", "zoho", "mandrill"]
    r = await asyncio.gather(asyncio.to_thread(txts, d), asyncio.to_thread(txts, "_dmarc." + d), asyncio.to_thread(txts, "_mta-sts." + d), asyncio.to_thread(txts, "_smtp._tls." + d),
                             asyncio.to_thread(txts, "default._bimi." + d), asyncio.to_thread(doh, d, "A", True), *(asyncio.to_thread(txts, f"{s}._domainkey.{d}") for s in sel))
    root, dmarc, sts, tlsrpt, bimi, dn = r[:6]
    spf = next((t for t in root if t.lower().startswith("v=spf1")), None)
    out = []
    if spf:
        lk = len(re.findall(r"\b(include:|a\b|mx\b|ptr\b|exists:|redirect=)", spf))
        out.append((("bad" if re.search(r"\+all|\?all", spf) else "warn" if "~all" in spf else "ok"), f"SPF: {spf[:160]}"))
        out.append(("bad" if lk > 10 else "ok", f"SPF DNS-lookups ≈ {lk} (лимит 10)"))
    else:
        out.append(("bad", "SPF: нет записи"))
    dm = next((t for t in dmarc if "v=dmarc1" in t.lower()), None)
    if dm:
        pol = (re.search(r"p=(\w+)", dm) or [0, "?"])[1]
        out.append(("ok" if pol in ("quarantine", "reject") else "warn", f"DMARC: p={pol}" + ("" if "rua=" in dm else " · нет rua (нет отчётов)") + f" · {dm[:100]}"))
    else:
        out.append(("bad", "DMARC: нет записи"))
    dk = [s for s, t in zip(sel, r[6:]) if any("v=dkim1" in x.lower() or "p=" in x for x in t)]
    out.append(("ok" if dk else "warn", "DKIM-селекторы: " + (", ".join(dk) if dk else "типовые не найдены (могут быть нестандартные)")))
    out.append(("ok" if any("STSv1" in t for t in sts) else "warn", "MTA-STS: " + ("есть" if sts else "нет")))
    out.append(("ok" if tlsrpt else "dim", "TLS-RPT: " + ("есть" if tlsrpt else "нет")))
    out.append(("ok" if bimi else "dim", "BIMI: " + ("есть" if bimi else "нет")))
    out.append(("ok" if dn.get("AD") else "warn", "DNSSEC: " + ("подпись валидна (AD)" if dn.get("AD") else "не включён / не валидируется")))
    return {"domain": d, "rows": out}


TAKEOVER = ("herokuapp.com", "herokudns.com", "github.io", "s3.amazonaws.com", "s3-website", "azurewebsites.net", "cloudapp.net", "trafficmanager.net", "blob.core.windows.net", "cloudfront.net",
            "fastly.net", "myshopify.com", "readthedocs.io", "bitbucket.io", "ghost.io", "surge.sh", "netlify.app", "wordpress.com", "zendesk.com", "statuspage.io", "unbouncepages.com",
            "helpscoutdocs.com", "tumblr.com", "webflow.io", "pantheonsite.io", "cargocollective.com", "uservoice.com", "freshdesk.com", "elasticbeanstalk.com")


@pro.get("/takeover")
async def p_takeover(domain: str, u: User = Depends(pro_user)):
    d = clean_domain(domain)
    rate(u, "takeover", 3, 300)
    try:
        j = await asyncio.to_thread(http_json, f"https://crt.sh/?q=%25.{d}&output=json", None, 40)
    except Exception as e:
        raise HTTPException(502, f"crt.sh не ответил: {e}")
    names = sorted({n.strip().lower().lstrip("*.") for row in j for n in str(row.get("name_value", "")).split("\n") if n.strip().lower().lstrip("*.").endswith(d)})[:80]
    sem = asyncio.Semaphore(8)

    async def one(n):
        async with sem:
            c = await asyncio.to_thread(doh, n, "CNAME")
            a = await asyncio.to_thread(doh, n, "A")
        cn = next((x["data"].rstrip(".") for x in c.get("Answer", []) if x.get("type") == 5), None)
        ips = [x["data"] for x in a.get("Answer", []) if x.get("type") == 1]
        risk = None
        if cn and any(cn.endswith(t) or t in cn for t in TAKEOVER):
            tgt = await asyncio.to_thread(doh, cn, "A")
            risk = "high" if tgt.get("Status") == 3 else "check"
        return {"name": n, "cname": cn, "ips": ips[:3], "risk": risk, "dead": a.get("Status") == 3 and not cn}
    rows = await asyncio.gather(*(one(n) for n in names))
    return {"domain": d, "count": len(rows), "rows": sorted(rows, key=lambda r: {"high": 0, "check": 1, None: 2}[r["risk"]])}


app.include_router(pro, dependencies=[Depends(cur_user)])


class NameBody(BaseModel):
    name: str = Field(min_length=2, max_length=32)


@app.post("/api/profile/name")
def set_name(b: NameBody, request: Request, response: Response, u: User = Depends(cur_user)):
    name = re.sub(r"\s+", " ", b.name).strip()
    if not 2 <= len(name) <= 32 or re.search(r"[<>]", name):
        raise HTTPException(400, "Имя: 2–32 символа, без < >")
    if u.sub != "local":
        with _db_lock:
            db = jload("users.json", {})
            db.setdefault(u.sub, {})["custom_name"] = name
            jsave("users.json", db)
    set_session(response, request, {"s": u.sub, "e": u.email, "n": name, "p": u.picture})
    return {"ok": True, "name": name}


app.include_router(cyber, dependencies=[Depends(cur_user)])
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
