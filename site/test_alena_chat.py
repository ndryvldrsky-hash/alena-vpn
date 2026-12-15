"""Синтетика без сети, ключей, файлов службы и вебхуков. Запуск из site/ через python3 -m unittest test_alena_chat."""
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, mock_open, patch

spec = importlib.util.spec_from_file_location("chat", Path(__file__).with_name("alena_chat.py"))
chat = importlib.util.module_from_spec(spec)
with patch("builtins.open", mock_open(read_data="сайт")):
    spec.loader.exec_module(chat)


def result(text, stop="stop"):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}, "finish_reason": stop}],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode())


def local(text, stop="stop"):
    value = {"done": True, "done_reason": stop, "message": {"content": text}, "prompt_eval_count": 10, "eval_count": 5}
    response = io.BytesIO(json.dumps(value).encode())
    response.status = 200
    return response


def stream(last="stop"):
    frames = [{"choices": [{"delta": {"content": chunk}, "finish_reason": flag}],
               "usage": {"total_tokens": n}}
              for chunk, flag, n in [("Да", None, 10), ("!", None, 11), ("", last, 11)]]
    return io.BytesIO(("".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n").encode())


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.stats = {"today": {}, "total": {}}
        self.session = {"lang": "ru", "messages": [{"role": "user", "content": "Привет"}]}
        env = patch.multiple(chat, QWEN_KEY="synthetic", QWEN_URL="https://test.invalid",
                             QWEN_UNTIL=chat.datetime(2099, 1, 1, tzinfo=chat.TZ),
                             QWEN_MODEL="synthetic-model", PROMPT_CV="резюме", PROMPT_TG="знакомый", PROMPT_SEKR="секретарь",
                             PROMPT_WA="сосед", _stats=self.stats, _save_stats=MagicMock(), _usluga_crm=lambda: "акция",
                             _sessions={}, _allowed=lambda _: True, _log=MagicMock())
        env.start()
        self.addCleanup(env.stop)
        network = patch.object(chat.urllib.request, "urlopen")
        self.call = network.start()
        self.addCleanup(network.stop)
        local_network = patch.object(chat.http.client, "HTTPConnection")
        self.conn = local_network.start().return_value
        self.addCleanup(local_network.stop)

    def local_body(self):
        args = self.conn.request.call_args.args
        self.assertEqual(args[:2], ("POST", "/api/chat"))
        data = json.loads(args[2])
        self.assertEqual(data["model"], "gemma3:4b")
        return data

    def body(self):
        req = self.call.call_args.args[0]
        self.assertEqual(req.full_url, "https://test.invalid/chat/completions")
        data = json.loads(req.data)
        self.assertEqual(data["model"], "synthetic-model")
        self.assertIsInstance(data["messages"][0]["content"], str)
        return data

    def post(self, **payload):
        h = MagicMock(path="/api/chat", headers={}, wfile=io.BytesIO())
        h._ip.return_value = "127.0.0.1"
        h._owner_intercept.return_value = False
        h._body.return_value = {"session": "demo", "message": "Привет", **payload}
        chat.Handler.do_POST(h)
        return [json.loads(line[5:]) for line in h.wfile.getvalue().splitlines() if line.startswith(b"data:")]

    def test_public_stream(self):
        self.call.return_value = stream()
        self.assertEqual(self.post(), [{"t": "Да"}, {"t": "!"}, {"done": True}])
        data = self.body()
        self.assertTrue(data["stream"])
        self.assertTrue(data["stream_options"]["include_usage"])
        self.assertIn("акция", data["messages"][0]["content"])
        self.assertEqual(self.stats["total"]["qwen_tokens"], 11)

    def test_cv_stream(self):
        self.call.return_value = stream("length")
        self.assertEqual(self.post(mode="cv")[-2:], [{"t": " …"}, {"done": True}])
        prompt = self.body()["messages"][0]["content"]
        self.assertIn("резюме", prompt)
        self.assertNotIn("акция", prompt)

    def test_no_retry_or_secret_leak(self):
        self.conn.request.side_effect = RuntimeError("sensitive")
        self.call.side_effect = RuntimeError("sensitive")
        self.assertEqual(self.post(), [{"error": chat.BUSY_TEXT["ru"]}])
        self.assertEqual(self.call.call_count, 1)
        self.assertNotIn("sensitive", str(chat._log.call_args))
        self.assertFalse(chat._sessions["demo"]["messages"])

    def test_interrupted_stream(self):
        self.call.return_value = stream(None)
        self.assertIn("error", self.post()[-1])
        self.assertEqual(self.call.call_count, 1)
        self.conn.request.assert_not_called()

    def test_context(self):
        messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": str(i)*2500} for i in range(10)]
        self.session["messages"] = messages + self.session["messages"]
        self.call.return_value = result("Ок")
        chat._stream_reply(self.session)
        sent = self.body()["messages"][1:]
        self.assertEqual(len(self.session["messages"]), 11)
        self.assertEqual(sent[0]["role"], "user")
        self.assertEqual(sent[-1]["content"], "Привет")
        self.assertLessEqual(sum(len(m["content"]) for m in sent), chat.HISTORY_CHARS)

    def test_bridges(self):
        for channel, prompt in [("whatsapp", "сосед"), ("secretary", "секретарь"), ("telegram_friend", "знакомый")]:
            h = MagicMock()
            self.conn.getresponse.return_value = local("Ответ")
            chat.Handler._bridge_turn(h, "demo", "ru", "Тайный текст", {"channel": channel})
            h._json.assert_called_once_with(200, {"reply": "Ответ", "cost_usd": 0.0})
            self.assertIn(prompt, self.local_body()["messages"][0]["content"])
            self.assertNotIn("Тайный текст", str(chat._log.call_args))
        self.call.assert_not_called()
        self.assertNotIn("qwen_tokens", self.stats["today"])

    def test_bridge_failure(self):
        self.conn.getresponse.return_value = local("Начало", "length")
        h = MagicMock()
        chat.Handler._bridge_turn(h, "demo", "ru", "Привет", {"channel": "secretary"})
        self.assertEqual(h._json.call_args.args[0], 502)
        self.call.assert_not_called()

    def test_bridge_helpers(self):
        summary = json.dumps({"lines": [1], "intent": "вопрос", "contact": ""})
        self.conn.getresponse.side_effect = [local(summary), local("שלום"), local("Привет")]
        h = MagicMock()
        chat.Handler._bridge_summarize(h, self.session)
        h._json.assert_called_with(200, {"text": "👤 Привет", "cost_usd": 0.0})
        chat.Handler._bridge_translate(h, {"text": "Привет", "to": "he"})
        self.assertIn("иврит", self.local_body()["messages"][0]["content"])
        h._json.assert_called_with(200, {"text": "שלום", "cost_usd": 0.0})
        self.assertEqual(chat.translate_ru("Hello"), ("Привет", 0.0))
        self.call.assert_not_called()

    def test_summary_uses_original(self):
        for channel, intent in [("cv", "вакансия"), ("site", "заявка")]:
            content = {"lines": [1], "summary": "Алёна попросила уточнить детали", "contact": "invented", "intent": intent}
            self.conn.getresponse.return_value = local(json.dumps(content))
            self.assertEqual(chat._summarize({**self.session, "channel": channel}),
                             {"summary": "👤 Привет", "contact": "", "intent": intent, "cost_usd": 0.0})
        self.call.assert_not_called()

    def test_bad_summary_preserves_text(self):
        self.conn.getresponse.return_value = local('{"lines":[2],"intent":"вопрос","contact":""}')
        out = chat._summarize(self.session)
        self.assertIn("Привет", out["summary"])
        self.assertEqual(out["contact"], "")
        self.call.assert_not_called()

    def test_local_outage(self):
        self.conn.request.side_effect = TimeoutError()
        self.assertEqual(chat.translate_ru("Hello"), ("Hello", 0.0))
        self.assertIn("Привет", chat._summarize(self.session)["summary"])
        self.call.assert_not_called()

    def test_no_key_and_expired_quota(self):
        for args in ({"QWEN_KEY": ""}, {"QWEN_UNTIL": chat.datetime(2020, 1, 1, tzinfo=chat.TZ)}):
            with patch.multiple(chat, **args):
                self.conn.getresponse.return_value = local("Резерв")
                self.assertEqual(chat._stream_reply(self.session)[0], "Резерв")
        self.call.assert_not_called()

    def test_retry_before_first_chunk(self):
        self.call.side_effect = TimeoutError()
        self.conn.getresponse.return_value = local("Резерв")
        self.assertEqual(self.post(mode="cv"), [{"t": "Резерв"}, {"done": True}])
        self.assertIn("резюме", self.local_body()["messages"][0]["content"])
        self.assertEqual(chat._log.call_args.args[0]["model"], chat.GEMMA_MODEL)
