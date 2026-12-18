"""Интерактивный режим языка для терминала CYBERDECK:  python langrepl.py <язык>
Если у языка есть родной REPL — запускает его. Иначе — мини-REPL: вводишь код, `.run` — выполнить."""
import os
import subprocess
import sys
import tempfile

import langs

C, D, R, G = "\033[36m", "\033[2m", "\033[0m", "\033[32m"


def main():
    lid = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
    l = langs.BY_ID.get(lid)
    if not l:
        print("Неизвестный язык. Доступно:", ", ".join(langs.BY_ID))
        return 1
    if not langs.installed(l):
        print(f"{l['name']} не установлен на этой машине.")
        print("Linux/Docker: установите пакет компилятора/интерпретатора (см. Dockerfile, FULL_LANGS=1).")
        print("Windows/macOS: установите через winget/choco/brew и перезапустите терминал.")
        return 2
    rc = langs.repl_cmd(l)
    print(f"{C}══ {l['name']} ══{R}")
    if rc:
        print(f"{D}родной REPL: {rc}   (выход — Ctrl+D / exit){R}")
        return subprocess.call(rc, shell=True)
    print(f"{D}Вводи код построчно. .run — выполнить · .clear — очистить · .show — показать · .exit — выход{R}")
    print(f"{D}Если нет точки входа (main) — код будет обёрнут автоматически.{R}")
    buf = []
    while True:
        try:
            line = input(f"{G}{l['id']}>{R} ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        s = line.strip()
        if s in (".exit", ".quit"):
            return 0
        if s == ".clear":
            buf.clear()
        elif s == ".show":
            print("\n".join(buf))
        elif s in (".run", ".r"):
            code = langs.prepare_snippet(l, "\n".join(buf))
            fd, path = tempfile.mkstemp(suffix="." + l["ext"], prefix="snip_")
            os.write(fd, code.encode())
            os.close(fd)
            out, rc_, timed, ms = langs.run_file(l, path, os.getcwd(), timeout=60)
            os.unlink(path)
            print(out + f"{D}[код {rc_}, {ms} мс{', ТАЙМАУТ' if timed else ''}]{R}")
            buf.clear()
        else:
            buf.append(line)


if __name__ == "__main__":
    sys.exit(main())
