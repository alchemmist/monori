# Copyright (c) 2026
"""Offline release watcher transitions."""

import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import watch


class WatchTest(unittest.TestCase):
    def test_hotfix_prevents_dispatch_without_opening_repair(self):
        with (
            patch.dict(watch.os.environ, RELEASE_WATCH="true"),
            patch.object(watch, "journal", return_value=({}, None)),
            patch.object(watch, "runs", side_effect=[[], [], [{"status": "waiting"}]]) as runs,
            patch.object(watch, "api", side_effect=[{"sha": "b" * 40}, [{"sha": "a" * 40}]]),
            patch.object(watch, "save") as save,
        ):
            watch.main()
            runs.assert_called_with("hotfix.yml")
            save.assert_not_called()

    def test_maintenance_failure_never_enters_canvas_while_run_is_active(self):
        manual = dict(id=19, status="in_progress", event="workflow_dispatch")
        with (
            patch.dict(watch.os.environ, RELEASE_WATCH="true"),
            patch.object(watch, "journal", return_value=({}, None)),
            patch.object(watch, "runs", side_effect=[[], [manual]]),
            patch.object(watch, "api", side_effect=[{"sha": "b" * 40}, [{"sha": "a" * 40}]]),
            patch.object(watch, "failed_jobs", return_value=True) as inspect,
            patch.object(watch, "save") as save,
        ):
            watch.main()
            inspect.assert_not_called()
            save.assert_not_called()

    def test_failed_rollback_stays_blocked_after_maintenance(self):
        record = {"id": 71, "sha": "a" * 40, "payload": {"mode": "rollback", "run": 18}}
        manual = dict(id=19, status="completed", event="workflow_dispatch", conclusion="failure")
        with (
            patch.dict(watch.os.environ, RELEASE_WATCH="true"),
            patch.object(watch, "journal", return_value=({}, None)),
            patch.object(watch, "runs", side_effect=[[], [manual], []]),
            patch.object(
                watch, "api", side_effect=[{"sha": "b" * 40}, [record], [{"state": "failure"}]]
            ),
            patch.object(watch, "save") as save,
            self.assertRaisesRegex(RuntimeError, "deployment 71 .*rollback status failure.*run 18"),
        ):
            watch.main()
        save.assert_not_called()

    def test_lost_event_recovers_only_registry_and_respects_cancellation(self):
        now = datetime.now(UTC)
        bot = {"login": "github-actions[bot]"}
        train = dict(
            id=45,
            run_attempt=1,
            event="workflow_dispatch",
            head_sha="b" * 40,
            updated_at=(now - timedelta(minutes=6)).isoformat(),
        )
        deployment = dict(id=18, creator=bot, payload={"mode": "reconcile"})
        with (
            patch.object(watch, "api", return_value=[dict(state="success", creator=bot)]) as api,
            patch.object(watch, "runs", return_value=[]) as runs,
        ):
            for title in ("Release " + train["head_sha"], "Release main / recover train 45"):
                cancelled = dict(display_title=title, conclusion="cancelled")
                self.assertFalse(watch.recover_delivery(train, [cancelled], deployment, now))
            for delta in (-5, 1440):
                self.assertFalse(
                    watch.recover_delivery(train, [], deployment, now + timedelta(minutes=delta))
                )
            api.assert_not_called()
            self.assertTrue(watch.recover_delivery(train, [], deployment, now))
            api.assert_called_with(
                "actions/workflows/github-release.yml/dispatches",
                "POST",
                ref="main",
                inputs={"operation": "recover-images", "train_id": "45", "bump": "patch"},
            )
            runs.return_value = [{"status": "waiting"}]
            self.assertFalse(watch.recover_delivery(train, [], deployment, now))
            runs.return_value = []
            api.return_value = [{"state": "failure"}]
            self.assertFalse(watch.recover_delivery(train, [], deployment, now))

    def test_decisions(self):
        run = dict(status="completed", head_sha="new", conclusion="failure", created_at="1")
        for trains, releases, head, expected in [
            ([], [], "old", "wait"),
            ([], [], "new", "dispatch"),
            ([run], [], "new", "failure"),
            ([run], [], "fixed", "dispatch"),
            ([dict(run, status="queued")], [], "new", "inspect"),
            ([dict(run, conclusion="success")], [], "new", "hold"),
            ([], [dict(run, event="workflow_run")], "new", "failure"),
        ]:
            self.assertEqual(watch.decision(trains, releases, head, "old")[0], expected)

    def test_only_exact_reconciled_train_releases_hold(self):
        train = dict(id=17, head_sha="candidate", status="completed", conclusion="success")
        for reviewed, expected in ((None, "hold"), (16, "hold"), (17, "dispatch")):
            with self.subTest(reviewed=reviewed):
                self.assertEqual(
                    watch.decision([train], [], "new", "live", reviewed=reviewed)[0], expected
                )

    def test_intervening_push_does_not_hide_enrolled_failure(self):
        run = {
            "status": "completed",
            "head_sha": "first",
            "conclusion": "failure",
            "created_at": "2026-12-27T20:01:00Z",
        }
        self.assertEqual(
            watch.decision([run], [], "second", "old", "2026-12-27T20:00:00Z"), ("failure", run)
        )
        self.assertEqual(
            watch.decision([run], [], "second", "old", "2026-12-27T20:02:00Z"), ("dispatch", None)
        )

    @patch("watch.save")
    @patch("watch.api")
    def test_wait_for_ack_and_merge(self, api, save):
        state = {"run": 42, "phase": "fix"}
        watch.incident(state)
        api.assert_not_called()
        head = {"ref": "release-fix-42", "repo": {"full_name": "alchemmist/monori"}}
        api.return_value = [{"number": 9, "state": "open", "head": head}]
        watch.incident(dict(state, phase="authoring"))
        queued = dict(state, phase="review", pr=9)
        save.assert_called_once_with(queued)
        watch.incident(queued)
        save.assert_called_once()
        api.return_value = {"merged": True, "head": head, "base": {"ref": "main"}}
        watch.incident(dict(queued, phase="reviewing"))
        save.assert_called_with({"resolved": 42})

    @patch("watch.api")
    def test_second_page_failure(self, api):
        api.side_effect = [{"jobs": [], "total_count": 101}, {"jobs": [{"conclusion": "failure"}]}]
        self.assertTrue(watch.failed_jobs({"id": 9}))
