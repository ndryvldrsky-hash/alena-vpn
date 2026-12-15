"""Проверки с выдуманной памятью и своей очередью, без сети."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

class Owner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/"owner_prompt.md").write_text("Фиктивная инструкция")
        (self.root/"context.md").write_text("Частные сведения")
        spec=importlib.util.spec_from_file_location("owner", Path(__file__).with_name("alena_owner_tailnet.py"))
        self.app = importlib.util.module_from_spec(spec)
        self.app.__file__=str(self.root/"app.py")
        with patch.dict(os.environ, {"STATE_DIRECTORY":tmp.name, "OWNER_QUEUE":"1"},clear=True):
            spec.loader.exec_module(self.app)

    def test_offline(self):
        with patch.object(self.app,"_post",side_effect=TimeoutError) as post:
            r=self.app.handle_chat(dict(message="Задание"))
            self.assertTrue(r["offline"])
            self.assertEqual(post.call_count,1)
            self.assertEqual(self.app._queue_all(),[])
            self.assertIn("В очередь · дословно",self.app.PAGE)
            self.assertNotIn("__QUEUE__",self.app.PAGE)
            self.assertEqual(self.app.handle_chat(dict(message="Задание",mode="queue"))["queued"],["Задание"])
            self.assertEqual(post.call_count,1)

    def test_no_rewrite(self):
        with patch.object(self.app,"_reply",return_value="Сделала!\n@@ОЧЕРЕДЬ@@ другое"):
            r=self.app.handle_chat(dict(message="Проверь свет"))
            self.assertEqual(r["queued"],["Проверь свет"])
            self.assertNotIn("Сделала",r["reply"])
            for question in ["Что такое облако?","Проверь, что такое облако","Как включить свет?", "Включи свет?"]:
                self.assertEqual(self.app.handle_chat(dict(message=question))["queued"],[])
            self.assertEqual(len(self.app._queue_all()),1)
            self.assertEqual(self.app.handle_chat(dict(message="Посмотри в Штабе состояние датчика кухни."))["queued"],["Посмотри в Штабе состояние датчика кухни."])
            self.assertEqual(self.app.handle_chat(dict(message="Включи свет"+" "*4000+"не надо"))["queued"],[])

    def test_cloud_isolation(self):
        self.app._save_history("default",[{"role":"user","content":"Старый вопрос"}])
        self.app._queue_add("Личное поручение")
        with patch.dict(os.environ,{"QWEN_API_KEY":"test"}), patch.object(self.app,"_post") as post:
            post.return_value={"choices":[{"message":{"content":"@@ОЧЕРЕДЬ@@ нельзя"},"finish_reason":"stop"}]}
            r=self.app.handle_chat(dict(message="Только это",mode="cloud"))
            self.assertEqual(r["queued"],[])
            self.assertEqual(len(self.app._queue_all()),1)
            sent=str(post.call_args.args[1])
            self.assertIn("Только это",sent)
            for s in ["Старый вопрос","Личное поручение","Частные сведения","Фиктивная инструкция"]:
                self.assertNotIn(s,sent)

    def test_local(self):
        with patch.object(self.app,"_post") as post:
            post.return_value={"message":{"content":"пятнадцать"},"done":True,"done_reason":"stop"}
            r=self.app.handle_chat(dict(message="6+9"))
            self.assertEqual(r["reply"],"пятнадцать")
            self.assertEqual(r["queued"],[])
            self.assertIn("Частные сведения",str(post.call_args.args[1]))
            self.assertIn("100.66.16.46",post.call_args.args[0])
            Path(self.app.CONTEXT_FILE).write_text("календарь погоды\n\n"+"пример "*2500)
            self.assertIn("календарь", self.app._memory("календарь"))
            self.assertLessEqual(len(self.app._memory("календарь")),4400)

if __name__=="__main__":
    unittest.main()
