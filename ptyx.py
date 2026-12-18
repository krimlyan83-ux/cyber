"""Cross-platform PTY session: POSIX `pty` module, or `pywinpty` on Windows."""
import asyncio
import os
import select
import shutil
import signal
import struct
import subprocess
import threading

IS_WIN = os.name == "nt"
if not IS_WIN:
    import fcntl
    import pty
    import termios


def _reap(proc):
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
        proc.wait()


class PtySession:
    """Spawns a shell on a pseudo-terminal. Output bytes arrive in `self.queue`;
    an empty bytes object means the shell has exited."""

    def __init__(self, cwd, env, rows=30, cols=100, limits=False):
        self.cwd, self.env, self.rows, self.cols, self.limits = cwd, env, rows, cols, limits
        self.queue = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        self._closed = False
        if IS_WIN:
            self._start_win()
        else:
            self._start_posix()

    # ---------- POSIX ----------
    def _start_posix(self):
        shell = self.env.get("SHELL") or shutil.which("bash") or "/bin/sh"
        self.master, slave = pty.openpty()
        self._set_winsize(self.rows, self.cols)
        self.proc = subprocess.Popen(
            [shell],
            stdin=slave, stdout=slave, stderr=slave,
            cwd=self.cwd, env=self.env,
            start_new_session=True, close_fds=True,
            preexec_fn=self._preexec,
        )
        os.close(slave)
        os.set_blocking(self.master, False)
        self._loop.add_reader(self.master, self._on_readable)

    def _preexec(self):
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        if self.limits:  # публичные аккаунты: ограничиваем ресурсы
            import resource
            for r, v in ((resource.RLIMIT_NPROC, 256), (resource.RLIMIT_FSIZE, 200 * 2**20), (resource.RLIMIT_CPU, 3600), (resource.RLIMIT_CORE, 0)):
                try:
                    resource.setrlimit(r, (v, v))
                except Exception:
                    pass

    def _on_readable(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        self.queue.put_nowait(data)
        if not data:
            try:
                self._loop.remove_reader(self.master)
            except Exception:
                pass

    def _set_winsize(self, rows, cols):
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    # ---------- Windows ----------
    def _start_win(self):
        from winpty import PtyProcess  # pip install pywinpty

        shell = shutil.which("pwsh") or shutil.which("powershell") or "cmd.exe"
        self.proc = PtyProcess.spawn(shell, cwd=self.cwd, env=self.env, dimensions=(self.rows, self.cols))
        threading.Thread(target=self._win_reader, daemon=True).start()

    def _win_reader(self):
        while True:
            try:
                data = self.proc.read(65536)
            except Exception:
                break
            if data:
                self._loop.call_soon_threadsafe(self.queue.put_nowait, data.encode("utf-8", "replace"))
        self._loop.call_soon_threadsafe(self.queue.put_nowait, b"")

    # ---------- common ----------
    def write(self, data: bytes):
        if self._closed:
            return
        if IS_WIN:
            self.proc.write(data.decode("utf-8", "replace"))
            return
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.master, view)
                view = view[n:]
            except BlockingIOError:
                select.select([], [self.master], [], 0.5)
            except OSError:
                return

    def resize(self, rows, cols):
        rows, cols = max(2, min(int(rows), 500)), max(2, min(int(cols), 500))
        self.rows, self.cols = rows, cols
        if self._closed:
            return
        if IS_WIN:
            self.proc.setwinsize(rows, cols)
        else:
            self._set_winsize(rows, cols)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if IS_WIN:
            try:
                self.proc.terminate(force=True)
            except Exception:
                pass
            return
        try:
            self._loop.remove_reader(self.master)
        except Exception:
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGHUP)
        except Exception:
            pass
        try:
            os.close(self.master)
        except OSError:
            pass
        threading.Thread(target=_reap, args=(self.proc,), daemon=True).start()
