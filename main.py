"""CYBERDECK backend: FastAPI + PTY terminal + live system stats + file API + cyber toolkit."""
import asyncio
import base64
import binascii
import codecs
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Optional

import psutil
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ptyx import PtySession

BASE = Path(__file__).parent.resolve()
WORKSPACE = Path(os.environ.get("CYBERDECK_ROOT") or (BASE / "workspace")).expanduser().resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)

SAMPLE_PY = '''import os
import platform

print("CYBERDECK online")
print("OS     :", platform.platform())
print("Python :", platform.python_version())
print("CPU    :", os.cpu_count(), "logical cores")
'''
if not any(WORKSPACE.iterdir()):
    (WORKSPACE / "hello.py").write_text(SAMPLE_PY, encoding="utf-8")
    (WORKSPACE / "notes.md").write_text("# CYBERDECK workspace\n\nФайлы здесь доступны из редактора и терминала.\n", encoding="utf-8")

# ----------------------------------------------------------------- auth
SECRET_ENV = {"CYBERDECK_PASSWORD", "CYBERDECK_SECRET"}
PASSWORD = os.environ.get("CYBERDECK_PASSWORD") or ""
if not PASSWORD:
    PASSWORD = secrets.token_urlsafe(12)
    print("=" * 60, f"\n CYBERDECK: пароль не задан, сгенерирован временный:\n   {PASSWORD}\n (задайте CYBERDECK_PASSWORD, чтобы он был постоянным)\n" + "=" * 60, flush=True)
SECRET = (os.environ.get("CYBERDECK_SECRET") or secrets.token_hex(32)).encode()
TOKEN_TTL = 12 * 3600
FAILS: dict = {}


def make_token() -> str:
    exp = str(int(time.time()) + TOKEN_TTL)
    return f"{exp}.{hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()}"


def valid_token(tok: str) -> bool:
    try:
        exp_s, sig = tok.split(".", 1)
        if int(exp_s) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sig, hmac.new(SECRET, exp_s.encode(), hashlib.sha256).hexdigest())


def client_ip(conn) -> str:
    xff = conn.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return conn.client.host if conn.client else "?"


def require_auth(request: Request):
    if not valid_token(request.cookies.get("cd_token", "")):
        raise HTTPException(401, "auth required")


def ws_ok(ws: WebSocket) -> bool:
    if not valid_token(ws.cookies.get("cd_token", "")):
        return False
    origin = ws.headers.get("origin")
    if origin and urllib.parse.urlparse(origin).netloc != ws.headers.get("host"):
        return False
    return True


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.setdefault("LANG", "C.UTF-8")
    return env


# ----------------------------------------------------------------- stats sampler
STATS: dict = {}
psutil.cpu_percent(percpu=True)
_prev_net = {"t": time.time(), "io": psutil.net_io_counters()}


def collect_stats() -> dict:
    now = time.time()
    io = psutil.net_io_counters()
    dt = max(now - _prev_net["t"], 1e-3)
    up = (io.bytes_sent - _prev_net["io"].bytes_sent) / dt
    down = (io.bytes_recv - _prev_net["io"].bytes_recv) / dt
    _prev_net.update(t=now, io=io)

    cpu = psutil.cpu_percent(percpu=True)
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    try:
        du = psutil.disk_usage(WORKSPACE.anchor or "/")
        disk = {"percent": du.percent, "used": du.used, "total": du.total}
    except Exception:
        disk = None

    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        i = p.info
        procs.append({"pid": i["pid"], "name": (i["name"] or "?")[:22],
                      "cpu": round(i["cpu_percent"] or 0, 1), "mem": round(i["memory_percent"] or 0, 1)})
    procs.sort(key=lambda x: x["cpu"], reverse=True)

    temp = None
    with contextlib.suppress(Exception):
        for _, entries in psutil.sensors_temperatures().items():
            if entries:
                temp = round(entries[0].current, 1)
                break
    battery = None
    with contextlib.suppress(Exception):
        b = psutil.sensors_battery()
        if b:
            battery = {"percent": round(b.percent), "plugged": b.power_plugged}
    load = None
    with contextlib.suppress(Exception):
        load = [round(x, 2) for x in os.getloadavg()]

    return {
        "ts": now, "cpu": cpu, "cpu_total": round(sum(cpu) / max(len(cpu), 1), 1),
        "mem": {"percent": vm.percent, "used": vm.used, "total": vm.total},
        "swap": {"percent": sw.percent, "used": sw.used, "total": sw.total},
        "disk": disk, "net": {"up": up, "down": down},
        "load": load, "temp": temp, "battery": battery,
        "procs": procs[:8], "uptime": int(now - psutil.boot_time()),
    }


async def sampler():
    global STATS
    while True:
        try:
            STATS = await asyncio.to_thread(collect_stats)
        except Exception as e:  # keep sampling no matter what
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
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.get("/healthz")
def healthz():
    return {"ok": True}


class LoginBody(BaseModel):
    password: str = Field(max_length=256)


@app.post("/api/login")
async def login(body: LoginBody, request: Request, response: Response):
    ip, now = client_ip(request), time.time()
    recent = [t for t in FAILS.get(ip, []) if now - t < 300]
    FAILS[ip] = recent
    if len(recent) >= 5:
        raise HTTPException(429, "Слишком много попыток. Подождите 5 минут.")
    if not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        recent.append(now)
        await asyncio.sleep(1)
        raise HTTPException(401, "Неверный пароль")
    FAILS.pop(ip, None)
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie("cd_token", make_token(), max_age=TOKEN_TTL, httponly=True, samesite="strict", secure=secure)
    return {"ok": True}


@app.get("/api/me", dependencies=[Depends(require_auth)])
def me():
    return {"ok": True}


@app.get("/api/sysinfo", dependencies=[Depends(require_auth)])
def sysinfo():
    ip = None
    with contextlib.suppress(Exception):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
    return {
        "hostname": socket.gethostname(), "os": platform.platform(), "python": platform.python_version(),
        "cores_physical": psutil.cpu_count(logical=False), "cores_logical": psutil.cpu_count(),
        "ram_total": psutil.virtual_memory().total, "ip": ip, "root": str(WORKSPACE),
    }


# ----------------------------------------------------------------- websockets
@app.websocket("/ws/term")
async def ws_term(ws: WebSocket):
    if not ws_ok(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    env = clean_env()
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    try:
        sess = PtySession(cwd=str(WORKSPACE), env=env)
    except Exception as e:
        await ws.send_text(f"\r\n[не удалось запустить шелл: {e}]\r\n")
        await ws.close()
        return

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
            kind = m.get("t")
            if kind == "i":
                sess.write(str(m.get("d", "")).encode())
            elif kind == "r":
                with contextlib.suppress(Exception):
                    sess.resize(m["r"], m["c"])

    tasks = [asyncio.create_task(out()), asyncio.create_task(inp())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        sess.close()
        with contextlib.suppress(Exception):
            await ws.close()


@app.websocket("/ws/stats")
async def ws_stats(ws: WebSocket):
    if not ws_ok(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        while True:
            if STATS:
                await ws.send_json(STATS)
            await asyncio.sleep(1)
    except Exception:
        pass


# ----------------------------------------------------------------- files
def safe(rel: str) -> Path:
    full = (WORKSPACE / (rel or "").lstrip("/\\")).resolve()
    if full != WORKSPACE and WORKSPACE not in full.parents:
        raise HTTPException(400, "Путь вне рабочей папки")
    return full


def rel_of(p: Path) -> str:
    return "" if p == WORKSPACE else p.relative_to(WORKSPACE).as_posix()


files = APIRouter(prefix="/api/fs", dependencies=[Depends(require_auth)])


class PathBody(BaseModel):
    path: str = Field(max_length=1024)


class WriteBody(PathBody):
    content: str = Field(max_length=5_000_000)


class RenameBody(PathBody):
    new_path: str = Field(max_length=1024)


@files.get("/list")
def fs_list(path: str = ""):
    d = safe(path)
    if not d.is_dir():
        raise HTTPException(404, "Папка не найдена")
    entries = []
    for c in d.iterdir():
        try:
            entries.append({"name": c.name, "path": rel_of(c), "is_dir": c.is_dir(),
                            "size": c.stat().st_size if c.is_file() else 0})
        except OSError:
            continue
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {"path": rel_of(d), "entries": entries}


@files.get("/read")
def fs_read(path: str):
    f = safe(path)
    if not f.is_file():
        raise HTTPException(404, "Файл не найден")
    if f.stat().st_size > 2_000_000:
        raise HTTPException(413, "Файл больше 2 МБ")
    raw = f.read_bytes()
    if b"\x00" in raw[:8192]:
        raise HTTPException(415, "Бинарный файл")
    return {"path": rel_of(f), "content": raw.decode("utf-8", "replace")}


@files.post("/write")
def fs_write(b: WriteBody):
    f = safe(b.path)
    if f == WORKSPACE or f.is_dir():
        raise HTTPException(400, "Это папка")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(b.content, encoding="utf-8")
    return {"ok": True}


@files.post("/mkdir")
def fs_mkdir(b: PathBody):
    safe(b.path).mkdir(parents=True, exist_ok=True)
    return {"ok": True}


@files.post("/delete")
def fs_delete(b: PathBody):
    f = safe(b.path)
    if f == WORKSPACE:
        raise HTTPException(400, "Нельзя удалить корень рабочей папки")
    if f.is_dir():
        shutil.rmtree(f)
    elif f.exists():
        f.unlink()
    else:
        raise HTTPException(404, "Не найдено")
    return {"ok": True}


@files.post("/rename")
def fs_rename(b: RenameBody):
    src, dst = safe(b.path), safe(b.new_path)
    if not src.exists() or dst.exists():
        raise HTTPException(400, "Источник не найден или цель уже существует")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    return {"ok": True}


app.include_router(files)


# ----------------------------------------------------------------- python runner
class RunBody(BaseModel):
    path: Optional[str] = None
    code: Optional[str] = Field(default=None, max_length=200_000)
    timeout: int = Field(15, ge=1, le=120)


@app.post("/api/run", dependencies=[Depends(require_auth)])
async def run_python(body: RunBody):
    cleanup = None
    if body.path:
        script = safe(body.path)
        if not script.is_file() or script.suffix != ".py":
            raise HTTPException(400, "Нужен существующий .py файл")
    elif body.code is not None:
        fd, name = tempfile.mkstemp(suffix=".py")
        os.write(fd, body.code.encode())
        os.close(fd)
        script = cleanup = Path(name)
    else:
        raise HTTPException(400, "Укажите path или code")
    env = clean_env()
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    started = time.time()
    timed_out = False
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-u", str(script), cwd=str(WORKSPACE), env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), body.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            out, _ = await proc.communicate()
            timed_out = True
    finally:
        if cleanup:
            with contextlib.suppress(OSError):
                cleanup.unlink()
    return {"output": out.decode("utf-8", "replace")[:200_000], "code": proc.returncode,
            "timed_out": timed_out, "ms": int((time.time() - started) * 1000)}


# ----------------------------------------------------------------- cyber toolkit (defensive / diagnostic)
cyber = APIRouter(prefix="/api/cyber", dependencies=[Depends(require_auth)])
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")


@cyber.get("/dns")
async def c_dns(host: str):
    host = host.strip()
    if not HOST_RE.match(host):
        raise HTTPException(400, "Некорректное имя хоста")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise HTTPException(404, f"Не разрешается: {e}")
    ips = sorted({i[4][0] for i in infos})
    reverse = []
    for ip in ips[:4]:
        try:
            name = await asyncio.wait_for(loop.run_in_executor(None, socket.gethostbyaddr, ip), 3)
            reverse.append({"ip": ip, "ptr": name[0]})
        except Exception:
            reverse.append({"ip": ip, "ptr": None})
    return {"host": host, "addresses": ips, "reverse": reverse}


def _pname(pid):
    try:
        return psutil.Process(pid).name() if pid else "?"
    except Exception:
        return "?"


def _conns():
    try:
        return psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):
        raise HTTPException(403, "Нужны права администратора, чтобы увидеть все сокеты")


@cyber.get("/listening")
def c_listening():
    rows = [{"addr": f"{c.laddr.ip}:{c.laddr.port}", "port": c.laddr.port, "pid": c.pid, "name": _pname(c.pid)}
            for c in _conns() if c.status == psutil.CONN_LISTEN]
    rows.sort(key=lambda r: r["port"])
    return {"rows": rows}


@cyber.get("/connections")
def c_connections():
    rows = [{"local": f"{c.laddr.ip}:{c.laddr.port}", "remote": f"{c.raddr.ip}:{c.raddr.port}",
             "pid": c.pid, "name": _pname(c.pid)}
            for c in _conns() if c.status == psutil.CONN_ESTABLISHED and c.raddr]
    return {"rows": rows[:200]}


class TextBody(BaseModel):
    text: str = Field(max_length=100_000)


@cyber.post("/hash")
def c_hash(b: TextBody):
    data = b.text.encode()
    return {n: hashlib.new(n, data).hexdigest() for n in ("md5", "sha1", "sha256", "sha512", "sha3_256", "blake2b")}


class EncodeBody(TextBody):
    mode: str


@cyber.post("/encode")
def c_encode(b: EncodeBody):
    t = b.text
    try:
        modes = {
            "b64enc": lambda: base64.b64encode(t.encode()).decode(),
            "b64dec": lambda: base64.b64decode(t, validate=True).decode("utf-8", "replace"),
            "hexenc": lambda: t.encode().hex(),
            "hexdec": lambda: bytes.fromhex(t.strip()).decode("utf-8", "replace"),
            "urlenc": lambda: urllib.parse.quote(t, safe=""),
            "urldec": lambda: urllib.parse.unquote(t),
            "rot13": lambda: codecs.encode(t, "rot_13"),
        }
        if b.mode not in modes:
            raise HTTPException(400, "Неизвестный режим")
        return {"result": modes[b.mode]()}
    except (binascii.Error, ValueError) as e:
        raise HTTPException(400, f"Не удалось преобразовать: {e}")


class PortBody(BaseModel):
    host: str
    ports: list[int] = Field(max_length=25)
    confirm_owner: bool = False


@cyber.post("/portcheck")
async def c_portcheck(b: PortBody):
    if not b.confirm_owner:
        raise HTTPException(400, "Подтвердите, что хост ваш или у вас есть письменное разрешение на проверку")
    host = b.host.strip()
    if not HOST_RE.match(host) or not b.ports or any(not 1 <= p <= 65535 for p in b.ports):
        raise HTTPException(400, "Некорректный хост или порты (1–65535, не более 25)")
    loop = asyncio.get_running_loop()
    try:
        ip = (await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM))[0][4][0]
    except socket.gaierror as e:
        raise HTTPException(404, f"Не разрешается: {e}")

    async def probe(port):
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(ip, port), 1.5)
            w.close()
            return {"port": port, "open": True}
        except Exception:
            return {"port": port, "open": False}

    return {"host": host, "ip": ip, "results": await asyncio.gather(*(probe(p) for p in b.ports))}


# --- внешние проверки: только публичные адреса, соединение идёт по уже проверенному IP (защита от SSRF / DNS-rebinding)
def public_ip(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise HTTPException(404, f"Не разрешается: {e}")
    ips = [ipaddress.ip_address(i[4][0]) for i in infos]
    if not ips or any(not ip.is_global for ip in ips):
        raise HTTPException(400, "Разрешены только публичные адреса (внутренняя сеть закрыта)")
    return str(ips[0])


def parse_target(raw: str):
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urllib.parse.urlparse(raw)
        port = u.port
    except ValueError:
        raise HTTPException(400, "Некорректный адрес")
    if u.scheme not in ("http", "https") or not u.hostname or not HOST_RE.match(u.hostname):
        raise HTTPException(400, "Некорректный адрес")
    path = (u.path or "/") + (("?" + u.query) if u.query else "")
    if re.search(r"[\s\x00-\x1f\x7f]", path):
        raise HTTPException(400, "Недопустимые символы в адресе")
    return u.scheme, u.hostname, port or (443 if u.scheme == "https" else 80), path


def _head(scheme, host, port, path):
    ip = public_ip(host)
    sock = socket.create_connection((ip, port), timeout=6)
    try:
        if scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        sock.settimeout(6)
        sock.sendall(f"HEAD {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: CYBERDECK-audit/1.0\r\nAccept: */*\r\nConnection: close\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 32768:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
    finally:
        sock.close()
    head = buf.split(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
    headers = {}
    for line in head[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return head[0], headers


class TargetBody(BaseModel):
    url: str = Field(max_length=300)


@cyber.post("/headers")
async def c_headers(b: TargetBody):
    scheme, host, port, path = parse_target(b.url)
    try:
        status, h = await asyncio.to_thread(_head, scheme, host, port, path)
    except HTTPException:
        raise
    except (OSError, ssl.SSLError) as e:
        raise HTTPException(502, f"Не удалось подключиться: {e}")
    spec = [("strict-transport-security", "HSTS"), ("content-security-policy", "CSP"), ("x-frame-options", "Clickjacking"),
            ("x-content-type-options", "nosniff"), ("referrer-policy", "Referrer-Policy"), ("permissions-policy", "Permissions-Policy")]
    checks = [{"name": n, "header": k, "present": k in h, "value": h.get(k, "")} for k, n in spec]
    leaks = [f"{k}: {h[k]}" for k in ("server", "x-powered-by", "x-aspnet-version") if k in h]
    return {"final": f"{scheme}://{host}{path}", "status": status, "checks": checks, "leaks": leaks,
            "score": sum(c["present"] for c in checks)}


def _tls(host, port):
    ip = public_ip(host)
    with socket.create_connection((ip, port), timeout=6) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as s:
            return s.getpeercert(), s.version(), s.cipher()[0]


@cyber.post("/tls")
async def c_tls(b: TargetBody):
    _, host, port, _p = parse_target(b.url)
    try:
        cert, ver, cipher = await asyncio.to_thread(_tls, host, 443 if port == 80 else port)
    except HTTPException:
        raise
    except ssl.SSLCertVerificationError as e:
        return {"valid": False, "error": e.verify_message}
    except (OSError, ssl.SSLError) as e:
        raise HTTPException(502, f"Не удалось подключиться: {e}")
    end = ssl.cert_time_to_seconds(cert["notAfter"])
    name = lambda t: ", ".join(v for x in t for _, v in x)
    return {"valid": True, "subject": name(cert["subject"]), "issuer": name(cert["issuer"]),
            "not_before": cert["notBefore"], "not_after": cert["notAfter"], "days_left": int((end - time.time()) // 86400),
            "protocol": ver, "cipher": cipher, "san": [v for _, v in cert.get("subjectAltName", [])]}


@cyber.get("/cidr")
def c_cidr(net: str):
    try:
        n = ipaddress.ip_network(net.strip(), strict=False)
    except ValueError:
        raise HTTPException(400, "Некорректная сеть, пример: 192.168.1.0/24")
    return {"network": str(n), "netmask": str(n.netmask), "wildcard": str(n.hostmask),
            "first": str(n[0]), "last": str(n[-1]), "broadcast": str(n.broadcast_address) if n.version == 4 else None,
            "addresses": n.num_addresses, "private": n.is_private, "version": n.version}


app.include_router(cyber)

# ----------------------------------------------------------------- static
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
