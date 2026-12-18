"""Таблица языков: запуск файлов, REPL, шеллы. Используется сервером (/api/run, /api/langs) и langrepl.py."""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

WIN = os.name == "nt"


def _l(id, name, ext, run=None, repl=None, need=None, wrap=None, shell=False, entry=None):
    return dict(id=id, name=name, ext=ext, run=run, repl=repl, need=need, wrap=wrap, shell=shell, entry=entry)


PY = "{py}"
LANGS = [
    _l("python", "Python", "py", PY + " -u {f}", PY + " -q", None),
    _l("javascript", "JavaScript (Node.js)", "js", "node {f}", "node", "node"),
    _l("typescript", "TypeScript", "ts", "tsx {f}", "tsx", "tsx"),
    _l("deno", "Deno", "deno.ts", "deno run -A {f}", "deno", "deno"),
    _l("bun", "Bun", "bun.js", "bun run {f}", "bun repl", "bun"),
    _l("bash", "Bash", "sh", "bash {f}", "bash", "bash", shell=True),
    _l("zsh", "Zsh", "zsh", "zsh {f}", "zsh", "zsh", shell=True),
    _l("sh", "POSIX sh", "sh", "sh {f}", "sh", "sh", shell=True),
    _l("fish", "Fish", "fish", "fish {f}", "fish", "fish", shell=True),
    _l("powershell", "PowerShell", "ps1", "pwsh -NoProfile -File {f}", "pwsh", "pwsh", shell=True),
    _l("cmd", "CMD / Batch", "bat", "cmd /c {f}", "cmd", "cmd", shell=True),
    _l("ruby", "Ruby", "rb", "ruby {f}", "irb", "ruby"),
    _l("php", "PHP", "php", "php {f}", "php -a", "php"),
    _l("perl", "Perl", "pl", "perl {f}", "perl -de 0", "perl"),
    _l("lua", "Lua", "lua", "lua {f}", "lua", ("lua", "lua5.4", "lua5.3", "luajit")),
    _l("r", "R", "R", "Rscript {f}", "R --quiet", "Rscript"),
    _l("julia", "Julia", "jl", "julia {f}", "julia", "julia"),
    _l("octave", "Octave / MATLAB", "m", "octave --no-gui {f}", "octave --no-gui", "octave"),
    _l("go", "Go", "go", "go run {f}", None, "go", 'package main\nimport "fmt"\nvar _ = fmt.Sprint\nfunc main() {\n%s\n}', entry=r"func\s+main"),
    _l("rust", "Rust", "rs", "rustc -o {o} {f} && {o}", None, "rustc", "fn main() {\n%s\n}", entry=r"fn\s+main"),
    _l("c", "C", "c", "gcc -o {o} {f} -lm && {o}", None, "gcc",
       "#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <math.h>\nint main(void) {\n%s\nreturn 0;\n}", entry=r"\bmain\s*\("),
    _l("cpp", "C++", "cpp", "g++ -std=c++17 -o {o} {f} && {o}", None, "g++",
       "#include <bits/stdc++.h>\nusing namespace std;\nint main() {\n%s\nreturn 0;\n}", entry=r"\bmain\s*\("),
    _l("java", "Java", "java", "java {f}", "jshell", "java",
       "public class Main {\npublic static void main(String[] args) throws Exception {\n%s\n}\n}", entry=r"static\s+void\s+main"),
    _l("kotlin", "Kotlin", "kt", "kotlinc {f} -include-runtime -d {o}.jar && java -jar {o}.jar", None, "kotlinc", "fun main() {\n%s\n}", entry=r"fun\s+main"),
    _l("scala", "Scala", "scala", "scala {f}", "scala", "scala"),
    _l("groovy", "Groovy", "groovy", "groovy {f}", "groovysh", "groovy"),
    _l("csharp", "C# (Mono)", "cs", "mcs -out:{o}.exe {f} && mono {o}.exe", "csharp", "mcs",
       "using System;\nclass P {\nstatic void Main() {\n%s\n}\n}", entry=r"static\s+\w+\s+Main"),
    _l("swift", "Swift", "swift", "swift {f}", "swift repl", "swift"),
    _l("dart", "Dart", "dart", "dart run {f}", None, "dart", "void main() {\n%s\n}", entry=r"void\s+main"),
    _l("haskell", "Haskell", "hs", "runghc {f}", "ghci", "runghc", "main :: IO ()\nmain = do\n%s", entry=r"^main\b"),
    _l("ocaml", "OCaml", "ml", "ocaml {f}", "ocaml", "ocaml"),
    _l("elixir", "Elixir", "exs", "elixir {f}", "iex", "elixir"),
    _l("erlang", "Erlang", "escript", "escript {f}", "erl", "escript"),
    _l("clojure", "Clojure", "clj", "clojure -M {f}", "clojure", "clojure"),
    _l("lisp", "Common Lisp", "lisp", "sbcl --script {f}", "sbcl", "sbcl"),
    _l("racket", "Racket / Scheme", "rkt", "racket {f}", "racket", "racket"),
    _l("prolog", "Prolog", "pl.pro", "swipl -q -f {f} -t halt", "swipl", "swipl"),
    _l("tcl", "Tcl", "tcl", "tclsh {f}", "tclsh", "tclsh"),
    _l("forth", "Forth", "fs", "gforth {f} -e bye", "gforth", "gforth"),
    _l("nim", "Nim", "nim", "nim c -r --hints:off --verbosity:0 -o:{o} {f}", None, "nim", 'echo ""\n%s'),
    _l("zig", "Zig", "zig", "zig run {f}", None, "zig"),
    _l("crystal", "Crystal", "cr", "crystal run {f}", "crystal i", "crystal"),
    _l("d", "D", "d", "gdc -o {o} {f} && {o}", None, ("gdc", "ldc2", "dmd"), "import std.stdio;\nvoid main() {\n%s\n}", entry=r"void\s+main"),
    _l("fortran", "Fortran", "f90", "gfortran -o {o} {f} && {o}", None, "gfortran", "program p\nimplicit none\n%s\nend program p", entry=r"(?i)^\s*program"),
    _l("pascal", "Pascal", "pas", "fpc -o{o} {f} && {o}", None, "fpc", "program p;\nbegin\n%s\nend.", entry=r"(?i)^\s*program"),
    _l("ada", "Ada", "adb", "gnatmake -o {o} {f} && {o}", None, "gnatmake"),
    _l("cobol", "COBOL", "cob", "cobc -x -free -o {o} {f} && {o}", None, "cobc"),
    _l("awk", "AWK", "awk", "awk -f {f}", None, "awk"),
    _l("sql", "SQL (SQLite)", "sql", "sqlite3 :memory: < {f}", "sqlite3", "sqlite3"),
    _l("smalltalk", "Smalltalk", "st", "gst {f}", "gst", "gst"),
]
BY_ID = {l["id"]: l for l in LANGS}
BY_EXT = {}
for _x in LANGS:
    BY_EXT.setdefault(_x["ext"].split(".")[-1], _x["id"])
BY_EXT.update({"py": "python", "js": "javascript", "mjs": "javascript", "sh": "bash", "pl": "perl", "m": "octave", "cs": "csharp", "ts": "typescript"})


def _first(cmd: str) -> str:
    return cmd.split()[0]


def installed(l) -> bool:
    if l["id"] == "python":
        return True
    need = l["need"] or _first(l["run"] or l["repl"])
    return any(shutil.which(n) for n in ((need,) if isinstance(need, str) else need))


def _fix_bin(cmd: str, l) -> str:
    """Подставляет реально найденный бинарник (lua5.4, ldc2, ...)."""
    if l["id"] == "lua":
        b = next((n for n in ("lua", "lua5.4", "lua5.3", "luajit") if shutil.which(n)), "lua")
        return cmd.replace("lua ", b + " ", 1) if cmd.startswith("lua ") else (b if cmd == "lua" else cmd)
    if l["id"] == "d":
        if shutil.which("gdc"):
            return cmd
        if shutil.which("ldc2"):
            return cmd.replace("gdc -o {o}", "ldc2 -of={o}", 1)
        return cmd.replace("gdc -o {o}", "dmd -of={o}", 1)
    return cmd


def quote(s: str) -> str:
    return subprocess.list2cmdline([s]) if WIN else shlex.quote(s)


def build(l, template: str, f: str = "", o: str = "") -> str:
    cmd = _fix_bin(template, l)
    return cmd.replace("{py}", quote(sys.executable)).replace("{f}", quote(f)).replace("{o}", quote(o))


def repl_cmd(l):
    return build(l, l["repl"]) if l["repl"] else None


def prepare_snippet(l, code: str) -> str:
    if not l["wrap"] or (l["entry"] and re.search(l["entry"], code, re.M)):
        return code
    body = "\n".join(("    " + ln if l["id"] == "haskell" else ln) for ln in code.splitlines())
    return l["wrap"] % body


def run_file(l, path: str, cwd: str, env=None, timeout=15, preexec=None):
    """Запускает файл на нужном языке. Возвращает (вывод, код, таймаут?)."""
    tmp = tempfile.mkdtemp(prefix="cd_")
    out_bin = os.path.join(tmp, "out")
    cmd = build(l, l["run"], path, out_bin)
    t0, timed = time.time(), False
    try:
        p = subprocess.Popen(cmd, shell=True, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, preexec_fn=preexec, start_new_session=not WIN)
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed = True
            try:
                import signal
                os.killpg(p.pid, signal.SIGKILL) if not WIN else p.kill()
            except Exception:
                p.kill()
            out, _ = p.communicate()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out.decode("utf-8", "replace"), p.returncode, timed, int((time.time() - t0) * 1000)


def listing():
    return [{"id": l["id"], "name": l["name"], "installed": installed(l), "shell": l["shell"],
             "mode": "repl" if l["repl"] else "snippet" if l["run"] else "none"} for l in LANGS]
