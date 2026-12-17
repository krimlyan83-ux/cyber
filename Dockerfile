FROM python:3.12-slim

# Набор утилит для терминала (диагностика сети, правка файлов, git)
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash curl wget git whois dnsutils iputils-ping traceroute mtr-tiny net-tools nmap netcat-openbsd openssh-client \
      procps htop nano vim-tiny tmux tree jq unzip zip openssl ca-certificates build-essential nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# Терминал работает от обычного пользователя, не от root
RUN useradd -m -s /bin/bash deck
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /home/deck/workspace && chown -R deck:deck /app /home/deck

USER deck
ENV PATH=/home/deck/.local/bin:$PATH HOME=/home/deck SHELL=/bin/bash PYTHONUNBUFFERED=1 CYBERDECK_ROOT=/home/deck/workspace
EXPOSE 8000
CMD ["sh", "-c", "python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
