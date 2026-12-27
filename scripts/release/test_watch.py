# Copyright (c) 2026
"""Offline release watcher transitions."""

import unittest
from unittest.mock import patch

import watch


class WatchTest(unittest.TestCase):
    def test_decisions(self):
        run = dict(status="completed", head_sha="new", conclusion="failure", created_at="1")
        for trains, releases, head, expected in [
            ([], [], "old", "wait"),
            ([], [], "new", "dispatch"),
            ([run], [], "new", "failure"),
            ([run], [], "fixed", "dispatch"),
            ([dict(run, status="queued")], [], "new", "inspect"),
            ([dict(run, conclusion="success")], [], "new", "wait"),
            ([], [dict(run, event="workflow_run")], "new", "failure"),
        ]:
            self.assertEqual(watch.decision(trains, releases, head, "old")[0], expected)

    @patch("watch.save")
    @patch("watch.event")
    @patch("watch.api")
    def test_one_session_per_stage(self, api, event, save):
        state = dict(run=42, phase="pending")
        opened = dict(number=9, state="open", merged=False)
        api.side_effect = [
            [],
            [],
            [opened],
            opened,
            opened,
            dict(opened, merged=True, base={"ref": "main"}),
        ]
        for _ in range(5):
            watch.incident(state)
        self.assertEqual([c.args[1] for c in event.call_args_list], ["fix", "review"])
        save.assert_called_with({"resolved": 42})

    @patch("watch.save")
    @patch("watch.event", side_effect=TimeoutError)
    def test_timeout_pauses(self, event, save):
        state = dict(run=42, phase="pending")
        with self.assertRaises(TimeoutError):
            watch.incident(state)
        with self.assertRaises(RuntimeError):
            watch.incident(state)
        event.assert_called_once()
        save.assert_called_once()
