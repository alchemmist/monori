# Copyright (c) 2026
import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

import publish


class ReleaseTest(unittest.TestCase):
    def test_only_reviewed_identical_release_trees_bridge_the_rewrite(self):
        old = "03fd52a5e1d258944cb9728c2b4ee9f245eda542"
        tree = "748549d2d4899e58cce2c01964190e759d7c05bb"
        with patch.object(publish, "run", side_effect=[old, tree, tree]):
            self.assertEqual(
                publish.notes_base("v0.0.10"), "f78656fa6a9a1a178dc6ac5e909811e9e27c24ff"
            )
        with (
            patch.object(publish, "run", side_effect=[old, tree, "changed"]),
            self.assertRaises(SystemExit),
        ):
            publish.notes_base("v0.0.10")

    def test_fallback_title(self):
        self.assertEqual(publish.plain_title("[site](url)"), r"\[site\]\(url\)")

    def test_group_direct_fallbacks(self):
        changes = [
            {"message": subject, "prs": []}
            for subject in ["Refresh ledger", "Fix calendar", "Update reports"]
        ]
        with patch.object(
            publish, "describe", side_effect=[None, ("Calendar", ["Fixed focus."]), None]
        ):
            self.assertEqual(
                publish.summary(changes),
                "#### Calendar\n\n- Fixed focus.\n\n"
                "#### Direct changes\n\n- Refresh ledger\n- Update reports",
            )

    def test_complete_first_parent_range_in_batches(self):
        shas = [f"{index:040x}" for index in range(63)]
        with (
            patch.object(publish, "run", side_effect=["\n".join(shas), *shas]) as git,
            patch.object(
                publish, "pull_requests", side_effect=lambda batch: [[] for _ in batch]
            ) as api,
        ):
            changes = publish.context("v0.0.10..HEAD")
        self.assertEqual(
            git.call_args_list[0].args, ("git", "rev-list", "--first-parent", "v0.0.10..HEAD")
        )
        self.assertEqual([x["message"] for x in changes], shas)
        self.assertEqual([len(c.args[0]) for c in api.call_args_list], [20, 20, 20, 3])

    @patch.dict(os.environ, GITHUB_REPOSITORY="test/repo", RELEASE_BUMP="patch")
    def test_full_attachment_survives_github_body_limit(self):
        history = "a" * 40 + " last commit"
        long_text = "Feature details\n\n" * 5000 + "Oldest change"
        with (
            patch.object(
                publish,
                "run",
                side_effect=["new", "v0.0.11", "prev", "prev", "new", "", history, history],
            ),
            patch.object(publish, "context", return_value=[]),
            patch.object(publish, "summary", return_value=long_text),
            patch.object(publish.subprocess, "run") as create,
        ):

            def inspect(args, **kwargs):
                document = publish.Path(args[4]).read_text()
                self.assertIn("Oldest change", document)
                self.assertIn(history, document)
                self.assertLess(len(kwargs["input"].encode()), 63000)
                self.assertIn("CHANGELOG.md", kwargs["input"])
                self.assertEqual(args[3], "v0.0.12")

            create.side_effect = inspect
            publish.main()
            create.assert_called_once()

    @patch("publish.run", return_value="v0.0.9\nv0.0.10\nv0.0.11-rc1\nnightly")
    def test_previous_release_uses_published_stable_versions_not_local_tags(self, run):
        self.assertEqual(publish.previous_release(), "v0.0.10")
        self.assertIn("--paginate", run.call_args.args)
        self.assertIn(".prerelease == false", run.call_args.args[-1])
        self.assertIn(".draft == false", run.call_args.args[-1])

    @patch.dict(os.environ, RELEASE_BUMP="patch")
    @patch("publish.run", side_effect=["new", "v0.0.11", "base", "base", "new", "v0.0.12"])
    @patch("subprocess.run")
    def test_orphan_next_tag_blocks_creation(self, create, _run):
        with self.assertRaisesRegex(SystemExit, "Tag v0.0.12 already exists"):
            publish.main()
        create.assert_not_called()

    def test_versions(self):
        self.assertEqual(publish.next_tag("v0.0.347", "patch"), "v0.0.348")
        self.assertEqual(publish.next_tag("v0.1.9", "minor"), "v0.2.0")
        self.assertEqual(publish.next_tag("v0.1.9", "major"), "v1.0.0")

    @patch.dict(
        os.environ,
        LITELLM_API_KEY="test",
        LITELLM_BASE_URL="https://example.org/v1",
    )
    @patch("urllib.request.urlopen")
    def test_summary(self, request):
        pr = {"number": 42, "title": "Fix totals"}
        changes = [{"message": "Merge", "prs": [pr]}, {"message": "Adjust rounding", "prs": [pr]}]
        content = json.dumps(
            {"title": "Totals", "bullets": ["Fixed rounding.", "Updated reports."]}
        )
        content = f"```json\n{content}\n```"
        request.return_value = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        )
        self.assertEqual(
            publish.summary(changes), "#### Totals (#42)\n\n- Fixed rounding.\n- Updated reports."
        )
        sent = request.call_args.args[0]
        self.assertEqual(json.loads(sent.data)["response_format"], {"type": "json_object"})
        self.assertEqual(json.loads(sent.data)["max_tokens"], 2048)
        self.assertNotIn("Authorization", sent.headers)
        self.assertEqual(sent.get_header("Authorization"), "Bearer test")
        with patch.dict(os.environ, LITELLM_BASE_URL="http://example.org"):
            self.assertIn("#### Pull request #42\n\n- Fix totals", publish.summary(changes))
        request.assert_called_once()
        request.side_effect = TimeoutError
        changes.append({"message": "Refresh ledger", "prs": []})
        with patch("time.sleep"):
            self.assertIn("#### Direct change\n\n- Refresh ledger", publish.summary(changes))
        first, second = [
            json.loads(call.args[0].data)["messages"][1]["content"]
            for call in request.call_args_list[1::3]
        ]
        self.assertIn("Adjust rounding", first)
        self.assertNotIn("Refresh ledger", first)
        self.assertNotIn("Fix totals", second)
        self.assertIn("Refresh ledger", second)

    @patch.dict(
        os.environ,
        LITELLM_API_KEY="test",
        LITELLM_BASE_URL="https://example.org/v1",
    )
    @patch("urllib.request.urlopen")
    def test_direct_commits_have_independent_sessions(self, request):
        subjects = ["Fix divider contrast\n\nKeep frozen columns opaque.", "Restore calendar focus"]
        content = json.dumps({"title": "Calendar", "bullets": ["Restored focus."]})
        request.side_effect = [
            *([TimeoutError] * 3),
            io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode()),
        ]
        with patch("time.sleep"):
            notes = publish.summary([{"message": subject, "prs": []} for subject in subjects])
        self.assertIn("- Fix divider contrast", notes)
        self.assertIn("#### Calendar\n\n- Restored focus.", notes)
        self.assertEqual(request.call_count, 4)
        for call, subject in zip(request.call_args_list[::3], subjects, strict=True):
            system, user = json.loads(call.args[0].data)["messages"]
            self.assertEqual(system["role"], "system")
            self.assertEqual(json.loads(user["content"]), {"pr": None, "commits": subject})

    @patch.dict(os.environ, LITELLM_API_KEY="test", LITELLM_BASE_URL="https://example.org/v1")
    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_retry_uses_only_muse_auto(self, request, sleep):
        content = json.dumps({"title": "Calendar", "bullets": ["Restored focus."]})
        request.side_effect = [
            TimeoutError,
            io.BytesIO(b"{}"),
            io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode()),
        ]
        notes = publish.summary([{"message": "Fix focus", "prs": []}])
        self.assertIn("#### Calendar", notes)
        self.assertEqual(
            [json.loads(call.args[0].data)["model"] for call in request.call_args_list],
            ["muse-auto"] * 3,
        )
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    @patch.dict(os.environ, LITELLM_API_KEY="test", LITELLM_BASE_URL="https://example.org/v1")
    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_missing_model_uses_title_immediately(self, request, sleep):
        request.side_effect = urllib.error.HTTPError(
            "https://example.org", 404, "Missing", {}, None
        )
        notes = publish.summary([{"message": "Fix focus", "prs": []}])
        self.assertIn("- Fix focus", notes)
        self.assertEqual(
            [json.loads(call.args[0].data)["model"] for call in request.call_args_list],
            ["muse-auto"],
        )
        sleep.assert_not_called()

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
