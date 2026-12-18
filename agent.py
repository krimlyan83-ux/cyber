"""Агент CYBERDECK для НОУТБУКА: шлёт реальные метрики этого компьютера в облачный CYBERDECK.
ПЕРВЫЙ раз:   python agent.py --url https://ТВОЙ-САЙТ.onrender.com --token ТОКЕН --install
              (--install добавит автозапуск; настройки запоминаются)
ДАЛЬШЕ:       ничего делать не надо — агент стартует вместе с системой (или просто: python agent.py)
Нужен только psutil:  pip install psutil"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import statscol

CFG = Path.home() / ".cyberdeck-agent.json"
HERE = Path(__file__).resolve().parent


def post(url, token, payload):
    req = urllib.request.Request(url.rstrip("/") + "/api/agent/push", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


def install():
    exe, script = sys.executable, str(HERE / "agent.py")
    if os.name == "nt":
        pyw = Path(exe).with_name("pythonw.exe")
        d = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
        (d / "cyberdeck-agent.bat").write_text(f'@echo off\nstart "" /min "{pyw if pyw.exists() else exe}" "{script}"\n')
        print("Автозапуск добавлен (папка Startup).")
    elif sys.platform == "darwin":
        pl = Path.home() / "Library/LaunchAgents/com.cyberdeck.agent.plist"
        pl.write_text(f'<?xml version="1.0"?><plist version="1.0"><dict><key>Label</key><string>com.cyberdeck.agent</string><key>ProgramArguments</key><array><string>{exe}</string><string>{script}</string></array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>')
        subprocess.call(["launchctl", "load", str(pl)])
        print("Автозапуск добавлен (LaunchAgent).")
    else:
        d = Path.home() / ".config/systemd/user"
        d.mkdir(parents=True, exist_ok=True)
        (d / "cyberdeck-agent.service").write_text(f"[Unit]\nDescription=CYBERDECK agent\n\n[Service]\nExecStart={exe} {script}\nRestart=always\n\n[Install]\nWantedBy=default.target\n")
        subprocess.call(["systemctl", "--user", "daemon-reload"])
        if subprocess.call(["systemctl", "--user", "enable", "--now", "cyberdeck-agent.service"]) == 0:
            print("Автозапуск добавлен (systemd --user).")
        else:
            a = Path.home() / ".config/autostart"
            a.mkdir(parents=True, exist_ok=True)
            (a / "cyberdeck-agent.desktop").write_text(f"[Desktop Entry]\nType=Application\nName=CYBERDECK agent\nExec={exe} {script}\n")
            print("Автозапуск добавлен (autostart .desktop).")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--token")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--install", action="store_true", help="добавить автозапуск")
    a = ap.parse_args()
    cfg = json.loads(CFG.read_text()) if CFG.exists() else {}
    if a.url:
        cfg["url"] = a.url
    if a.token:
        cfg["token"] = a.token
    if not cfg.get("url") or not cfg.get("token"):
        sys.exit("Первый запуск: python agent.py --url https://САЙТ --token ТОКЕН --install")
    CFG.write_text(json.dumps(cfg))
    if a.install:
        install()
    col = statscol.Collector(disk_path="C:\\" if os.name == "nt" else "/")
    info, n = statscol.static_info(), 0
    print("CYBERDECK agent ->", cfg["url"], "(Ctrl+C — стоп)")
    time.sleep(1)
    while True:
        t0 = time.time()
        try:
            post(cfg["url"], cfg["token"], {"stats": col.sample(), "info": info})
            if n % 60 == 0:
                print(time.strftime("%H:%M:%S"), "ok")
            n += 1
        except Exception as e:
            print("нет связи:", e)
            time.sleep(5)
        time.sleep(max(0.05, a.interval - (time.time() - t0)))


if __name__ == "__main__":
    main()
