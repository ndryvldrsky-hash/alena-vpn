#!/usr/bin/env python3
"""«Рон» — рекрутер-тренажёр для проб перевода звонка (30.09.2026).

Twilio звонит на A54 (twilio_звонок.py в аддоне HA, параметр Url) и берёт указания отсюда:
  POST /twilio/ron/<SECRET>/start   — первая реплика Рона + <Gather input="speech" he-IL>
  POST /twilio/ron/<SECRET>/turn    — Twilio прислал SpeechResult (что ответил кандидат) → Gemma в роли Рона пишет
                                       следующую реплику по смыслу ответа → <Say> + снова <Gather>; в конце — <Hangup>
Рон реагирует на ответы (просьба пользователя: «не тупо загонять фразы по порядку»). Разговор — по CallSid в памяти.
SECRET — случайный кусок пути (ссылку знает только аддон); Twilio-подпись не проверяем, но путь не угадать.
Слушает 127.0.0.1:8095; наружу — nginx location /twilio/ в конфиге kulagin.org.
Исходник — репозиторий alena-vpn (site/ron_twilio.py); на VPS — /usr/local/lib/alena-chat/ron.py, служба ron-twilio,
модель на Кузнице через Tailscale, секрет пути RON_SECRET в окружении службы.
"""
import json
import os
import re
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from xml.sax.saxutils import escape

import http.client

MODEL = "gemma3:4b"
SECRET = os.environ.get("RON_SECRET", "")
VOICE = "Google.he-IL-Standard-B"
MAX_TURNS = 10
calls = {}                       # CallSid → {"history": [...], "turns": n, "ts": время}
lock = threading.Lock()


def twiml_say_gather(text, action, end=False):
    # 30.09: медленнее (85 %) — пользователь тренируется, не успевает читать подсказки
    say = f'<Say voice="{VOICE}" language="he-IL"><prosody rate="85%">{escape(text)}</prosody></Say>'
    if end:
        return f"<Response>{say}<Pause length=\"1\"/><Hangup/></Response>"
    gather = (f'<Gather input="speech" language="he-IL" speechTimeout="2" timeout="10" action="{action}" '
              f'method="POST" actionOnEmptyResult="true">{say}</Gather>')
    return f"<Response><Pause length=\"1\"/>{gather}<Redirect method=\"POST\">{action}</Redirect></Response>"


INTRO = "שלום אנדריי, מדבר רון מגטר גרופ. נוח לך לדבר עכשיו על המשרה בפתח תקווה?"
BYE = "תודה רבה על השיחה. אשלח לך הודעה עם הפרטים על הריאיון. להתראות!"
# Вопросы выбираются по смыслу ответа. Резерв с корректным мужским родом и без длинных пауз.
TOPICS = {
    "camera": ("מצלמ|התקנ", "איזה סוג של מצלמות התקנת בעצמך?"),
    "network": ("רשת|תקשורת|כבל", "איך אתה בודק אם כבל רשת תקין?"),
    "experience": ("ניסיון|עבד|טכנאי", "תוכל לתת לי דוגמה לתקלה שפתרת בעבודה?"),
    "car": ("רישיון|רכב|אוטו", "האם תוכל להגיע ללקוחות גם מחוץ לעיר?"),
    "shifts": ("שעות|משמר|בוקר|ערב", "האם תוכל לעבוד גם בשעות הערב?"),
    "pay": ("שכר|משכור|כסף|שקל", "מה ציפיות השכר שלך לשעה?"),
    "start": ("מתי|תחיל|שבוע", "מתי תוכל להתחיל לעבוד?"),
    "first": ("", "איזה ניסיון יש לך בהתקנת מצלמות וברשתות תקשורת?"),
    "drive": ("", "יש לך רישיון נהיגה ורכב?"),
    "field": ("", "אתה מוכן לעבוד בשטח אצל לקוחות?"),
}


def followup(messages, turns):
    last = messages[-1]["content"]
    said = [json.loads(m["content"])["say"] for m in messages if m["role"]=="assistant"]
    if turns > MAX_TURNS:
        return BYE, True
    if not last or re.search("לחזור|תחזור|שוב|לאט|לא שמעתי|לא הבנתי",last):
        return "כמובן. " + said[-1].removeprefix("כמובן. ") if said else INTRO, False
    remaining = {k:q for k,(_,q) in TOPICS.items() if not any(q in s for s in said)}
    if not remaining or turns>=8:
        return BYE, True
    try:
        return generate(messages,remaining), False
    except Exception as e:
        print("Кузница:", type(e).__name__, flush=True)
        for key, (pattern, question) in TOPICS.items():
            if key in remaining and pattern and re.search(pattern,last):
                return question, False
        return remaining.get("first",next(iter(remaining.values()))), False


def generate(messages, remaining):
    """Местная модель выбирает уточнение по смыслу реплик. Текст в телефонию берём из словаря."""
    schema = {"type":"object","properties":{"question":{"type":"string","enum":list(remaining)}},
              "required":["question"]}
    instructions = ("Выбери самый уместный следующий вопрос на основании последнего ответа кандидата. "
                    "При простом согласии в начале спроси об опыте (first). Не спрашивай о том, что уже сказано. "
                    "Ключи и вопросы: " + json.dumps(remaining,ensure_ascii=False))
    dialog = "\n".join(("Рон: "+json.loads(m["content"])["say"] if m["role"]=="assistant" else "Кандидат: "+m["content"])
                      for m in messages)
    data = {"model":MODEL, "stream":False, "format":schema,
            "messages":[{"role":"system","content":instructions},{"role":"user","content":dialog}],
            "options":{"temperature":0, "num_ctx":16384, "num_predict":45}}
    conn = http.client.HTTPConnection("100.66.16.46",11434,timeout=7)
    try:
        conn.request("POST", "/api/chat", json.dumps(data,ensure_ascii=False).encode(), {"Content-Type":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Кузница недоступна")
        result = json.load(response)
    finally:
        conn.close()
    if not result.get("done") or result.get("done_reason") != "stop":
        raise ValueError("Ответ оборван")
    return remaining[json.loads(result["message"]["content"])["question"]]


def ron_reply(sid, heard):
    with lock:
        c = calls.setdefault(sid, {"history": [], "turns": 0, "ts": time.time()})
        c["turns"] += 1
        c["ts"] = time.time()
        if heard is not None:
            c["history"].append({"role":"user","content":heard.strip()[:1200]})
        msgs = list(c["history"])
        turns = c["turns"]
    say, end = (INTRO,False) if heard is None else followup(msgs,turns)
    with lock:
        calls[sid]["history"].append({"role": "assistant", "content": json.dumps({"say": say, "end": end}, ensure_ascii=False)})
    print(time.strftime("%H:%M:%S"), sid[-6:], "услышал:", heard, "| Рон:", say, "| end" if end else "", flush=True)
    return say, end


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        parts = self.path.split("?")[0].strip("/").split("/")          # twilio/ron/<secret>/<действие>
        if len(parts) != 4 or parts[:2] != ["twilio", "ron"] or not SECRET or parts[2] != SECRET:
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
        sid = form.get("CallSid", "нет")
        action = f"/twilio/ron/{SECRET}/turn"
        if parts[3] == "start":
            say, end = ron_reply(sid, None)
        elif parts[3] == "turn":
            say, end = ron_reply(sid, form.get("SpeechResult", ""))
        else:
            self.send_response(404)
            self.end_headers()
            return
        body = twiml_say_gather(say, action, end).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        with lock:                                                   # старые разговоры — вон
            for k in [k for k, v in calls.items() if time.time() - v["ts"] > 3600]:
                calls.pop(k, None)


if __name__ == "__main__":
    print("ron-twilio: 127.0.0.1:8095", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8095), H).serve_forever()
