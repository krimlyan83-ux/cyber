FROM python:3.12-slim

# Базовый набор: сеть, редакторы + популярные языки (C, C++, Go, Rust, Java, Ruby, PHP, Lua, Perl, Node/TS, SQL, shell'ы)
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash zsh fish curl wget git whois dnsutils iputils-ping traceroute mtr-tiny net-tools nmap netcat-openbsd openssh-client \
      procps htop nano vim-tiny tmux tree jq unzip zip openssl ca-certificates build-essential nodejs npm \
      golang-go rustc cargo default-jdk-headless ruby php-cli lua5.4 sqlite3 tcl gawk \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g tsx typescript

# Тяжёлые языки (Haskell, OCaml, Erlang/Elixir, R, Scala, C#, Fortran, COBOL, Lisp, Prolog, Nim, D, Ada, Octave ...)
# включаются переменной сборки FULL_LANGS=1 (сборка дольше и образ больше)
ARG FULL_LANGS=0
RUN if [ "$FULL_LANGS" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends \
      gfortran fp-compiler ghc ocaml-nox elixir erlang-nox r-base-core racket sbcl swi-prolog-nox mono-mcs mono-runtime \
      scala groovy nim gdc gnat gnucobol gforth gnu-smalltalk octave clojure \
    && rm -rf /var/lib/apt/lists/* && npm install -g deno bun || true; fi

RUN useradd -m -s /bin/bash deck
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /home/deck/workspace /app/data && chown -R deck:deck /app /home/deck

USER deck
ENV PATH=/home/deck/.local/bin:$PATH HOME=/home/deck SHELL=/bin/bash PYTHONUNBUFFERED=1 \
    CYBERDECK_ROOT=/home/deck/workspace CYBERDECK_DATA=/app/data CYBERDECK_CLOUD=1
EXPOSE 8000
CMD ["sh", "-c", "python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
