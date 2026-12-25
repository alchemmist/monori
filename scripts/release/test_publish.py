# Copyright (c) 2026
import io
import json
import os
import unittest
from unittest.mock import patch

import publish


class ReleaseTest(unittest.TestCase):
    def test_fallback_title(self):
        self.assertEqual(publish.plain_title("[site](url)"), r"\[site\]\(url\)")

    def test_versions(self):
        self.assertEqual(publish.next_tag("v0.0.347", "patch"), "v0.0.348")
        self.assertEqual(publish.next_tag("v0.1.9", "minor"), "v0.2.0")
        self.assertEqual(publish.next_tag("v0.1.9", "major"), "v1.0.0")

    @patch.dict(
        os.environ,
        LITELLM_API_KEY="test",
        LITELLM_MODEL="qwen",
        LITELLM_BASE_URL="https://example.org/v1",
    )
    @patch("urllib.request.urlopen")
    def test_summary(self, request):
        changes = [{"message": "Merge", "prs": [{"number": 42, "title": "Fix totals"}]}]
        request.return_value = io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": "<think>private</think>Fixed totals."}}]}
            ).encode()
        )
        self.assertEqual(publish.summary(changes), "Fixed totals.")
        sent = request.call_args.args[0]
        self.assertNotIn("Authorization", sent.headers)
        self.assertEqual(sent.get_header("Authorization"), "Bearer test")
        with patch.dict(os.environ, LITELLM_BASE_URL="http://example.org"):
            self.assertIn("Fix totals (#42)", publish.summary(changes))
        request.assert_called_once()
        request.side_effect = TimeoutError
        self.assertIn("Fix totals (#42)", publish.summary(changes))

    @patch("publish.run", return_value="abc </details>\ndef Fix totals")
    def test_collapsed(self, _run):
        body = publish.notes("Highlights", "HEAD", "https://example.org")
        self.assertIn("<summary>Commits (2)</summary>", body)
        self.assertIn("abc &lt;/details&gt;", body)
        self.assertEqual(body.count("</details>"), 1)

    @patch("publish.run", side_effect=["abc", "v1.2.3", "abc", "abc", ""])
    @patch("subprocess.run")
    def test_rerun(self, create, _run):
        publish.main()
        create.assert_not_called()
