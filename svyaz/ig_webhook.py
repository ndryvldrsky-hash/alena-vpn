#!/usr/bin/env python3
"""Связная — приёмник вебхуков Instagram на VPS (svyaz.kulagin.org/ig/webhook → 127.0.0.1:8790), 16.11.2026.

Хозяин: «подключи нормальный API официальный» → «Давай следующий шаг» (вебхуки, чтобы сообщения приходили сразу).
GET  — проверка подписки Meta: hub.mode=subscribe и hub.verify_token == /etc/svyaz/verify_token → вернуть hub.challenge.
POST — подпись X-Hub-Signature-256 (HMAC-SHA256 тела секретом приложения /etc/svyaz/app_secret); верна → толчок в Home Assistant
       по tailnet (вебхук, адрес в /etc/svyaz/ha_webhook_url), там shell_command сразу запускает instagram_приём.py (тот читает
       сообщения через API, пушит и пишет Связной). Тело события в HA не передаётся — только «есть новое» и поля событий.
Журнал — /var/log/svyaz_ig_webhook.log (без тел сообщений).
"""
import hashlib, hmac, json, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

П = "/etc/svyaz"
ЛОГ = "/var/log/svyaz_ig_webhook.log"


def прочесть(имя):
    return open(f"{П}/{имя}").read().strip()


def лог(*ч):
    with open(ЛОГ, "a") as f:
        f.write(time.strftime("%F %T ") + " ".join(map(str, ч)) + "\n")


class Обработчик(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def ответ(self, код, тело=b""):
        self.send_response(код)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(тело)))
        self.end_headers()
        self.wfile.write(тело)

    def do_GET(self):
        q = parse_qs(urlsplit(self.path).query)
        if q.get("hub.mode", [""])[0] == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", [""])[0], прочесть("verify_token")):
            лог("подписка подтверждена")
            return self.ответ(200, q.get("hub.challenge", [""])[0].encode())
        лог("GET отказ", self.headers.get("X-Real-IP", ""))
        self.ответ(403)

    def do_POST(self):
        тело = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        подпись = self.headers.get("X-Hub-Signature-256", "")
        верно = "sha256=" + hmac.new(прочесть("app_secret").encode(), тело, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(подпись, верно):
            лог("POST: подпись не сошлась, отброшено")
            return self.ответ(403)
        self.ответ(200, b"ok")                     # Meta ждёт 200 быстро — толкаем HA уже после ответа
        try:
            d = json.loads(тело)
            поля = sorted({ch.get("field") or ("messaging" if e.get("messaging") else "?") for e in d.get("entry", [])
                          for ch in (e.get("changes") or [{}])})
        except Exception:
            поля = ["?"]
        try:
            req = urllib.request.Request(прочесть("ha_webhook_url"), method="POST", data=json.dumps({"поля": поля}).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10)
            лог("событие", ",".join(поля), "→ HA")
        except Exception as e:
            лог("событие", ",".join(поля), "→ HA НЕ дошло:", repr(e)[:120])


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8790), Обработчик).serve_forever()
