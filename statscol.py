"""Сбор реальных метрик машины (psutil). Используется и сервером, и агентом на ноутбуке."""
import contextlib
import os
import platform
import socket
import time

import psutil


def cpu_model() -> str:
    with contextlib.suppress(Exception):
        if os.name == "nt":
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        if platform.system() == "Darwin":
            import subprocess
            return subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2).strip()
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def static_info() -> dict:
    ip = None
    with contextlib.suppress(Exception):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
    return {"hostname": socket.gethostname(), "os": platform.platform(), "python": platform.python_version(),
            "cpu_model": cpu_model(), "cores_physical": psutil.cpu_count(logical=False),
            "cores_logical": psutil.cpu_count(), "ram_total": psutil.virtual_memory().total, "ip": ip}


class Collector:
    def __init__(self, disk_path="/"):
        self.disk_path = disk_path
        self.ncpu = psutil.cpu_count() or 1
        psutil.cpu_percent(percpu=True)
        self.prev_t, self.prev_io = time.time(), psutil.net_io_counters()
        self.procs, self.procs_t = [], 0.0

    def _procs(self, now):
        if now - self.procs_t < 2:
            return self.procs
        rows = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            i = p.info
            # cpu_percent у psutil — «на одно ядро» (может быть >100); делим на число ядер как в диспетчере задач
            rows.append({"pid": i["pid"], "name": (i["name"] or "?")[:22],
                         "cpu": round((i["cpu_percent"] or 0) / self.ncpu, 1), "mem": round(i["memory_percent"] or 0, 1)})
        rows.sort(key=lambda x: (x["cpu"], x["mem"]), reverse=True)
        self.procs, self.procs_t = rows[:8], now
        return self.procs

    def sample(self) -> dict:
        now = time.time()
        io = psutil.net_io_counters()
        dt = max(now - self.prev_t, 1e-3)
        up = max(io.bytes_sent - self.prev_io.bytes_sent, 0) / dt
        down = max(io.bytes_recv - self.prev_io.bytes_recv, 0) / dt
        self.prev_t, self.prev_io = now, io
        cpu = psutil.cpu_percent(percpu=True)
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        disk = None
        with contextlib.suppress(Exception):
            du = psutil.disk_usage(self.disk_path)
            disk = {"percent": du.percent, "used": du.used, "total": du.total}
        freq = None
        with contextlib.suppress(Exception):
            f = psutil.cpu_freq()
            freq = round(f.current) if f else None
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
        return {"ts": now, "cpu": cpu, "cpu_total": round(sum(cpu) / max(len(cpu), 1), 1), "freq": freq,
                "mem": {"percent": vm.percent, "used": vm.used, "total": vm.total},
                "swap": {"percent": sw.percent, "used": sw.used, "total": sw.total},
                "disk": disk, "net": {"up": up, "down": down}, "load": load, "temp": temp, "battery": battery,
                "procs": self._procs(now), "uptime": int(now - psutil.boot_time()),
                "nproc": len(psutil.pids())}
