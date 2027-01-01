import unittest

from review_scope import smoke_only


class ReviewScopeTest(unittest.TestCase):
    def test_budget_presentation(self):
        self.assertTrue(
            smoke_only(
                [
                    "docs/budgeting.md",
                    "web/src/pages/BudgetPage.tsx",
                    "web/src/components/YearEdges.test.tsx",
                    "web/src/components/yearedges.css",
                ]
            )
        )

    def test_unknown_and_mixed_changes_require_full_review(self):
        self.assertFalse(smoke_only([]))
        for path in (
            "web/src/api.ts",
            "mobile/ios/App.swift",
            "web/src/pages/Login.tsx",
            "Cargo.lock",
        ):
            with self.subTest(path=path):
                self.assertFalse(smoke_only(["web/src/pages/BudgetPage.tsx", path]))
