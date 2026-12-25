"""Outbound boundary regression tests using synthetic strings and a mock transport."""
import copy
import json
import os
import unittest
from unittest.mock import patch

import privacy
import provider


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.mobile = "139" + "0000" * 2
        self.document = "000000" + "20000101" + "000X"
        self.email = "demo+qa" + "@" + "example.invalid"
        self.secret = "-".join(("fictional", "transport", "key"))
        self.token = "gh" + "p_" + "test" * 9

    def test_preserves_non_sensitive_values(self):
        text = "新品１２号｜平面 A/B 测试，30 秒视频 9:16。3–9 秒 [K1] 选择手账。"
        data = {"facts": text, "channels": ["视频号", "小红书"], "duration": 30}
        self.assertEqual(privacy.outgoing(data), data)
        self.assertEqual(privacy.mask("task-follow-up-notes"), "task-follow-up-notes")
        self.assertEqual(privacy.mask("Basic design"), "Basic design")

    def test_contacts_and_identity(self):
        for value in (self.mobile, "+86 " + self.mobile, "-".join(("139", "0000", "0000")),
                      "\u200b".join(self.mobile),
                      "１３９" + "００００ " + "００００", self.document,
                      self.document.lower(), "000000 " + "20000101" + " 0000",
                      "000000" + "000101" + "000", self.email,
                      self.email.replace("@", "＠")):
            with self.subTest(kind=len(value)):
                self.assertRegex(privacy.mask("联系" + value + "。"), r"^联系【[^】]+已隐藏】。$")

    def test_token_patterns_and_overlaps(self):
        for token in (self.token, "github_" + "pat_" + "a" * 24,
                      "sk" + "-" + "proj-" + "x" * 18,
                      "Bearer " + "m" * 20, "eyJ" + ".".join(["d" * 10] * 3)):
            self.assertEqual(privacy.mask(token), "【凭据已隐藏】")
        for label in ("api_key=", "Token: ", "client-secret = ", "密码：", '"password": "'):
            self.assertEqual(privacy.mask(label + self.secret), label + "【凭据已隐藏】")
        self.assertNotIn("example.invalid", privacy.mask(self.mobile + "@example.invalid"))

    def test_api_request_is_sanitized_and_inputs_unchanged(self):
        private = "仅后台可见"
        brief = dict(title="新品", brand="春季", channels=["视频号"], duration=15,
                     audience=self.document, facts=self.mobile, owner=private, due=private,
                     deliveryNote=private, knowledge=private, priority=private,
                     _hits=[dict(id="K1", title=self.email, text=self.token, raw=private)])
        upstream = {"strategy": self.email, "story": self.secret, "other": private}
        before = copy.deepcopy((brief, upstream))
        output = json.dumps({"choices": [{"message": {"content": "已完成"}}]}).encode()
        with patch.dict(os.environ, BRIEFLINE_BASE_URL="http://127.0.0.1:1/v1",
                        BRIEFLINE_MODEL="mock", BRIEFLINE_API_KEY=self.secret), \
                patch.object(provider, "_request", return_value=output) as request:
            for role in ("strategy", "copy", "story", "design", "review"):
                provider.generate(role, brief, upstream, self.mobile)
                _, key, body = request.call_args.args
                self.assertEqual(key, self.secret)
                for value in (private, self.mobile, self.document, self.email, self.token, self.secret):
                    self.assertNotIn(value.encode(), body)
                user = json.loads(json.loads(body)["messages"][1]["content"])
                self.assertEqual(user["brief"]["title"], brief["title"])
                self.assertEqual(user["brief"]["duration"], 15)
                self.assertEqual(user["feedback"], "【手机号已隐藏】")
                self.assertEqual(user["sources"][0]["id"], "K1")
                self.assertEqual(user["artifacts"]["story"], "【凭据已隐藏】")
        self.assertEqual(before, (brief, upstream))


if __name__ == "__main__":
    unittest.main()
