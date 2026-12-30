# Copyright (c) 2026
import os
import re
import unittest
from pathlib import Path

ROOT = Path(os.environ.get("MONORI_REPOSITORY_ROOT", Path(__file__).resolve().parents[2]))
DOCS = ROOT / "docs"


def routes(page: str) -> set[str]:
    return set(re.findall(r"(?<!!)\[[^\]\n]+\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", page))


class TestWiki(unittest.TestCase):
    def test_routes_ignore_images_and_fragments(self) -> None:
        page = "[guide](wiki/test.md#intro) ![image](shot.md) [same](#intro) [other](guide.md)"
        assert routes(page) == {"wiki/test.md", "guide.md"}

    def test_agent_entry_points(self) -> None:
        links = routes((ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        assert "docs/README.md" in links
        assert "docs/wiki/maintenance.md" in links

    def test_router_destinations(self) -> None:
        links = routes((DOCS / "README.md").read_text(encoding="utf-8"))
        for name in ("entities", "symptoms", "maintenance"):
            assert f"wiki/{name}.md" in links
            assert (DOCS / "wiki" / f"{name}.md").is_file()
        for page in (DOCS / "wiki").glob("*.md"):
            assert page.relative_to(DOCS).as_posix() in links
