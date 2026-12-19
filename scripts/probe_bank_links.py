# Copyright (c) 2026
"""
Check transaction navigation in a temporary browser without exporting bank data.
"""

from __future__ import annotations

import argparse
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

START = {
    "tbank": "https://www.tbank.ru/mybank/operations/",
    "yandex_pay": "https://bank.yandex.ru/my/transactions-history",
}


def assess(bank: str, listing: str, links: list[str], details: tuple[str, str, str]) -> str:
    """
    Report only structural evidence, never URLs, IDs or query values.
    """
    first, second, repeat = details
    origin = urlsplit(START[bank]).netloc
    try:
        pages = [urlsplit(url) for url in (listing, first, second, repeat)]
    except ValueError:
        return "Invalid URL"
    if any(page.scheme != "https" or page.netloc != origin for page in pages):
        return "Unexpected origin"
    if listing in (first, second) or first == second:
        return "No distinct detail URLs"
    if first != repeat:
        return "Unstable detail URL"
    _, a, b, _ = pages
    parts = [name for name in ("path", "query", "fragment") if getattr(a, name) != getattr(b, name)]
    if not parts:
        return "No distinct detail URLs"
    unique = all(links.count(url) == 1 for url in (first, second))
    return f"Candidate only; differs by {', '.join(parts)}; unique list anchors: {unique}"


def main() -> None:
    """
    Observe user-driven navigation only; never follow captured detail links.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", choices=START)
    bank = parser.parse_args().bank
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            page = browser.new_page()
            page.goto(START[bank], wait_until="domcontentloaded")
            input("Sign in in Chromium. Show two transactions A and B together. Press Enter here. ")
            listing = page.url
            links: list[str] = page.locator("a[href]").evaluate_all(
                "(nodes) => nodes.map(n => n.href)"
            )

            def capture(label: str) -> str:
                input(f"Open {label} in the same tab, wait for details, then press Enter here. ")
                return page.url

            details = (capture("A"), capture("B"), capture("A again"))
            sys.stdout.write(assess(bank, listing, links, details) + "\n")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
