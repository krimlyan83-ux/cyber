"""Агент CYBERDECK для НОУТБУКА: шлёт реальные метрики этого компьютера в облачный CYBERDECK.
Запуск:  python agent.py --url https://ТВОЙ-САЙТ.onrender.com --token ТОКЕН   (токен — в панели «ПОДКЛЮЧИТЬ НОУТБУК»)
Нужен только psutil:  pip install psutil"""
import argparse
import json
import time
import urllib.request

import statscol


def post(url, token, payload):
    req = urllib.request.Request(url.rstrip("/") + "/api/agent/push", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args()
    col, info, n = statscol.Collector(disk_path=("C:\\" if __import__("os").name == "nt" else "/")), statscol.static_info(), 0
    print("CYBERDECK agent: отправляю метрики ->", a.url, "(Ctrl+C — стоп)")
    time.sleep(1)
    while True:
        t0 = time.time()
        try:
            post(a.url, a.token, {"stats": col.sample(), "info": info})
            if n % 30 == 0:
                print(time.strftime("%H:%M:%S"), "ok")
            n += 1
        except Exception as e:
            print("ошибка отправки:", e)
            time.sleep(3)
        time.sleep(max(0.05, a.interval - (time.time() - t0)))


if __name__ == "__main__":
    main()
