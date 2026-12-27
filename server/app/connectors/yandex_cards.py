# Copyright (c) 2026
"""Read individual payment details without losing the selected history page."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from monori.server.app.connectors.bank_links import detail_url, operation_ref
from monori.server.app.connectors.base import (
    PublicConnectorError,
)

if TYPE_CHECKING:
    from monori.common import JsonValue
    from monori.server.app.connectors.diagnostics import Stage
    from monori.server.app.connectors.playwright import (
        Page,
    )

HISTORY_READ_FAILED = "Yandex Pay could not read the history page. Retry the requested period."
_VISIBLE_DETAILS = """
    const selector = 'dialog[open], [role="dialog"], [aria-modal="true"], [popover]:popover-open';
    const dialogs = [...document.querySelectorAll(selector)].filter(el =>
        el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
        !el.closest('[aria-hidden="true"], [inert]'));
"""

_OPEN_DETAIL = (
    "expected => {"
    + _VISIBLE_DETAILS
    + """
    const target = new URL(expected);
    const current = new URL(location.href);
    const filter = current.searchParams.get('filterId');
    if (current.origin !== target.origin || current.pathname !== target.pathname ||
        current.searchParams.has('modal') || current.searchParams.getAll('filterId').length > 1 ||
        (filter && filter !== target.searchParams.get('filterId'))) return 'scope';
    if (dialogs.length) return 'busy';
    const links = document.querySelectorAll('main a[aria-haspopup="true"][href]');
    const matches = [...links].filter(a => {
        if (!URL.canParse(a.href)) return false;
        const url = new URL(a.href);
        return a.getClientRects().length && getComputedStyle(a).visibility === 'visible' &&
            (!a.target || a.target === '_self') && !a.hasAttribute('download') &&
            url.origin === target.origin && url.pathname === target.pathname && !url.hash &&
            url.searchParams.size === 2 && ['filterId', 'modal'].every(k =>
                url.searchParams.get(k) === target.searchParams.get(k));
    });
    if (matches.length !== 1) return 'links';
    matches[0].click();
    return 'opened';
}
"""
)

_DETAIL_CARD = (
    "() => {"
    + _VISIBLE_DETAILS
    + r"""
    const roots = dialogs.filter(el => !dialogs.some(other => other !== el && other.contains(el)));
    if (roots.length !== 1 || roots[0].querySelector('[aria-busy="true"]')) return null;
    const lines = roots[0].innerText.split(/\n+/).map(s => s.trim()).filter(Boolean);
    const labels = ['способ оплаты', 'карта списания', 'откуда списали', 'источник списания',
        'карта оплаты', 'чем оплачено', 'откуда списано', 'списано \u0441 карты',
        '\u0441 карты', 'payment method', 'paid with', 'charged to', 'payment card'];
    const source = new RegExp('^(?:' + labels.join('|') + ')(?:\\s*:\\s*|\\s+|$)', 'i');
    const tails = new Set();
    let found = false;
    for (const [i, line] of lines.entries()) {
        const label = line.match(source);
        if (!label) continue;
        found = true;
        const value = line.slice(label[0].length).trim() || lines[i+1] || '';
        for (const m of value.matchAll(/(?:[*•●]|[·xX]{2,})\s*([0-9]{4})(?!\d)/g)) tails.add(m[1]);
    }
    if (tails.size === 1) return '*' + [...tails][0];
    return found ? 'unmasked' : 'no_source';
}
"""
)


_CARD_POLL_ATTEMPTS = 12


def _wait_for_card(page: Page, before: str, ref: str) -> tuple[str, Stage]:
    """Allow an asynchronously populated dialog to settle before reporting a missing source."""
    stage: Stage = "pay_card_no_navigation"
    for _ in range(_CARD_POLL_ATTEMPTS):
        page.wait_for_timeout(100)
        if page.url == before:
            continue
        if operation_ref("yandex_pay", page.url) != ref:
            raise PublicConnectorError(HISTORY_READ_FAILED)
        value = page.evaluate(_DETAIL_CARD)
        if isinstance(value, str) and re.fullmatch(r"\*[0-9]{4}", value):
            return value, "pay_card_found"
        if value == "unmasked":
            stage = "pay_card_missing"
        elif value == "no_source":
            stage = "pay_card_no_source"
        else:
            stage = "pay_card_no_dialog"
    return "", stage


def _detail_card(page: Page, ref: str) -> tuple[str, Stage]:
    """Require the requested modal and a complete return to the original history."""
    before = page.url
    target = detail_url(ref)
    if not target:
        return "", "pay_card_scope"
    status = _open_detail(page, target, before)
    if status != "opened":
        if status == "scope":
            return "", "pay_card_scope"
        return "", "pay_card_busy" if status == "busy" else "pay_card_link"
    result = _wait_for_card(page, before, ref)
    if page.url == before:
        return "", "pay_card_no_navigation"
    if operation_ref("yandex_pay", page.url) != ref:
        raise PublicConnectorError(HISTORY_READ_FAILED)
    page.keyboard.press("Escape")
    for _ in range(10):
        page.wait_for_timeout(100)
        if page.url == before:
            return result
    raise PublicConnectorError(HISTORY_READ_FAILED)


def _open_detail(page: Page, target: str, before: str) -> JsonValue:
    status = page.evaluate(_OPEN_DETAIL, target)
    if status == "busy":
        page.wait_for_timeout(350)
        if page.url != before:
            raise PublicConnectorError(HISTORY_READ_FAILED)
        status = page.evaluate(_OPEN_DETAIL, target)
    return status
