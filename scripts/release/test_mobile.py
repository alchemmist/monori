# Copyright (c) 2027
import io
import os
import unittest
from unittest.mock import patch

import mobile
import publish
import train


class MobilePlan(unittest.TestCase):
    def test_selects_only_requested_channels(self):
        with (
            patch.dict(os.environ, ANDROID_RELEASE="", IOS_VERIFY_RELEASE="enabled"),
            patch.object(mobile, "candidate", return_value=("v0.0.12",)),
            patch("sys.stdout", new_callable=io.StringIO) as outputs,
        ):
            mobile.plan()
            self.assertEqual(outputs.getvalue(), "version=0.0.12\nios=enabled\n")

    def test_mobile_jobs_can_cross_the_actions_page_boundary(self):
        first = {"total_count": 101, "jobs": [{"id": i} for i in range(100)]}
        with patch.object(train, "api") as api:
            api.side_effect = [first, {"total_count": 101, "jobs": [{"id": 100}]}]
            self.assertEqual(len(train.attempt_jobs("url", 1)), 101)
            api.side_effect = [first, {"total_count": 101, "jobs": [{"id": 99}]}]
            self.assertRaises(SystemExit, train.attempt_jobs, "url", 1)

    def test_no_candidate_freezes_noop(self):
        with (
            patch.object(mobile, "candidate", return_value=None),
            patch("sys.stdout", new_callable=io.StringIO) as outputs,
        ):
            mobile.plan()
            self.assertEqual(outputs.getvalue(), "version=noop\n")

    def test_noop_cannot_turn_into_unverified_release(self):
        with (
            patch.dict(os.environ, MOBILE_VERSION="noop"),
            patch.object(publish, "candidate", return_value=("v0.0.12",)),
            self.assertRaises(SystemExit),
        ):
            publish.main()

    def test_never_publish_changed_candidate(self):
        for candidate in [None, ("v0.0.13",)]:
            with (
                self.subTest(candidate=candidate),
                patch.dict(os.environ, MOBILE_VERSION="0.0.12"),
                patch.object(publish, "candidate", return_value=candidate),
                patch.object(publish.subprocess, "run") as create,
            ):
                self.assertRaises(SystemExit, publish.main)
                create.assert_not_called()
