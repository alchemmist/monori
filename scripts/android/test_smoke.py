# Copyright (c) 2026
import unittest
from unittest.mock import MagicMock, patch

import smoke


class AccessibilityReads(unittest.TestCase):
    @patch("smoke.time.sleep")
    @patch("smoke.adb", return_value="")
    @patch("smoke.shell")
    def test_partial_read_cannot_replay_tap(
        self, shell: MagicMock, adb: MagicMock, sleep: MagicMock
    ) -> None:
        node = '<node text="Open demo" bounds="[2,4][6,8]"/>'
        shell.side_effect = ["<hierarchy>" + node, f"<hierarchy>{node}</hierarchy>", ""]
        smoke.ui("Open demo", tap=True)
        self.assertEqual(shell.call_count, 3)
        self.assertIn(
            "timeout -k 2 40 uiautomator dump --compressed", shell.call_args_list[0].args[0]
        )
        shell.assert_called_with("input", "tap", "4", "6")

    @patch("smoke.time.sleep")
    @patch("smoke.shell", return_value="")
    def test_missing_hierarchy_fails_closed(self, shell: MagicMock, sleep: MagicMock) -> None:
        self.assertRaises(RuntimeError, smoke.hierarchy)
        reads = [call for call in shell.call_args_list if "uiautomator" in call.args[0]]
        self.assertEqual(len(reads), 3)
