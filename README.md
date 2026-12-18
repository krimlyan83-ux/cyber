# CYBERDECK 2.0

Терминал (PTY, 50 языков) + редактор + живая телеметрия + глобус с поиском по IP + кибер-лаборатория. Вход — только через Google.

## Локально (ноутбук — видны реальные данные именно этого ПК)
```
pip install -r requirements.txt
python main.py            # http://127.0.0.1:8000  (без GOOGLE_CLIENT_ID вход по временному паролю из консоли)
```
Для Google-входа локально: `GOOGLE_CLIENT_ID=... python main.py`

## Render (облако) — переменные Environment
| Переменная | Значение |
|---|---|
| `GOOGLE_CLIENT_ID` | Client ID из Google Cloud (тип «Web application») |
| `CYBERDECK_ADMIN_EMAILS` | твоя Gmail (через запятую — несколько) |
| `CYBERDECK_SECRET` | любая длинная случайная строка (в render.yaml создаётся сама) |
| `CYBERDECK_PUBLIC_SHELL` | `0` — терминал только у админа; `1` — у всех (с лимитами) |
| `FULL_LANGS` | `1` — поставить все 50 языков (долгая сборка) |

Google Cloud → APIs & Services → Credentials → Create OAuth client ID → Web application →
**Authorized JavaScript origins**: `https://ТВОЙ-САЙТ.onrender.com` (и `http://localhost:8000` для локального теста). Redirect URI не нужен.

## Данные ноутбука при облачном запуске
Облако физически не видит твой ноутбук. Нажми в шапке «⟲ НОУТБУК» — там готовая команда:
`python agent.py --url https://САЙТ --token ТОКЕН` (нужен `pip install psutil`, файлы agent.py + statscol.py). Метрики пойдут в реальном времени.

## Горячие клавиши
Ctrl+Alt — выбор языка терминала (Enter — тут, Shift+Enter — в новом терминале). Ctrl+S — сохранить файл.

## v3.1: профиль, PRO, Telegram-бот
Новые переменные Render: `TG_BOT_TOKEN`, `TG_ADMIN_CHAT_ID`, `TG_REVIEWS_CHANNEL`, `PAY_REQUISITES`, `PRO_PRICE_USDT`, `PRO_DAYS`, `CRYPTOBOT_TOKEN`, `CYBERDECK_PRO_SHELL`.
Данные (пользователи, PRO, заявки) хранятся в `data/` — на бесплатном Render диск стирается при перезапуске: подключи Persistent Disk к `/app/data`
или выдавай PRO через переменную `CYBERDECK_PRO_EMAILS` (почты через запятую) / команду бота `/grant email дни`.
Ноутбук: один раз `python agent.py --url ... --token ... --install` — дальше агент стартует сам.

## v3.2: подключение устройства без установки
Без Python и psutil: сайт сам определяет ОС и даёт установщик (Windows — .bat двойным кликом, Linux/macOS — одна команда). Используются только встроенные PowerShell / sh.
Телефоны и устройства без помощника показывают данные прямо из браузера (Compute Pressure, батарея, сеть, память, GPU). Разрешения запрашиваются одной кнопкой при первом входе.
