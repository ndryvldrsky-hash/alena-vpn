import unittest
from unittest.mock import patch
from xml.etree import ElementTree
import ron_twilio as ron


class Ron(unittest.TestCase):
    def setUp(self):
        state = patch.object(ron, "calls", {})
        state.start()
        self.addCleanup(state.stop)

    def test_first_repeat(self):
        with patch.object(ron,"generate",return_value=ron.TOPICS["camera"][1]) as generate:
            start,end=ron.ron_reply("sample",None)
            self.assertFalse(end)
            self.assertIn("שלום",start)
            question,_=ron.ron_reply("sample","מצלמות")
            again,_=ron.ron_reply("sample","אפשר לחזור על השאלה לאט?")
            self.assertIn(question,again)
            self.assertEqual(generate.call_count,1)
            xml=ElementTree.fromstring(ron.twiml_say_gather(again,"/sample"))
            self.assertIsNotNone(xml.find("Gather"))

    def test_fallback(self):
        with patch.object(ron,"generate",side_effect=TimeoutError):
            ron.ron_reply("sample",None)
            follow,end=ron.ron_reply("sample","מצלמות")
            self.assertFalse(end)
            self.assertIn("מצלמות",follow)
            for _ in range(ron.MAX_TURNS):
                bye,end=ron.ron_reply("sample","כן")
                if end:
                    break
            self.assertTrue(end)
            self.assertIn("להתראות",bye)
