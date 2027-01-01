# Copyright (c) 2026
import unittest

import clock


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.run = dict(
            id=45,
            run_attempt=1,
            status="in_progress",
            conclusion=None,
            path=".github/workflows/github-release.yml",
            head_branch="main",
            head_repository={"full_name": clock.REPO},
            head_sha="a" * 40,
            event="repository_dispatch",
        )
        self.request = dict(run=45, attempt=1, sha="a" * 40, operation="cancel")
        self.jobs = [
            dict(name="Admission: admitted", conclusion="success"),
            dict(name="lint", conclusion="failure"),
        ]

    def test_failed_checks_never_cancel(self):
        self.assertIsNone(clock.target(self.request, self.run, self.jobs))
        self.assertIsNone(clock.target(self.request, self.run, self.jobs[:1]))
        advisory = dict(name="Visual regression (advisory)", conclusion="failure")
        self.assertIsNone(clock.target(self.request, self.run, [self.jobs[0], advisory]))
        self.assertIsNone(clock.target(self.request, dict(self.run, head_branch="next"), self.jobs))
        self.jobs.append(dict(name="qg-verified", conclusion="success"))
        self.assertIsNone(clock.target(self.request, self.run, self.jobs))

    def test_single_failed_publisher_retries_by_job_id(self):
        self.run.update(status="completed", conclusion="failure")
        self.request.update(operation="retry-publish")
        self.jobs[1:] = [
            dict(name="qg-verified", conclusion="success"),
            dict(name="candidate", conclusion="success"),
            dict(name="publish", conclusion="failure", id=789, run_attempt=1),
        ]
        self.assertIsNone(clock.target(self.request, self.run, self.jobs))
        self.jobs[-1]["steps"] = [dict(name="Transient registry failure", conclusion="failure")]
        self.assertIsNone(clock.target(dict(self.request, operation="cancel"), self.run, self.jobs))
        self.assertEqual(clock.target(self.request, self.run, self.jobs), "jobs/789/rerun")
        for field, value in (("run_attempt", 2), ("conclusion", "cancelled"), ("id", 46)):
            self.assertIsNone(
                clock.target(self.request, dict(self.run, **{field: value}), self.jobs)
            )
        self.jobs[-1]["name"] = "promote"
        self.assertIsNone(clock.target(self.request, self.run, self.jobs))
