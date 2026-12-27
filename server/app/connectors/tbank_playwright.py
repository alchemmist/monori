# Copyright (c) 2026
"""
T-Bank connector that drives the real web cabinet with Playwright.

This logs into ``www.tbank.ru`` **as you** and reads the operations list.
If no rows appear, it downloads the operations export.
Neither path uses undocumented JSON APIs.

To avoid an SMS on every sync it uses a **persistent browser profile** (a
directory kept next to the database): cookies and the "this browser is trusted"
device identity survive between syncs, so as long as the session stays valid no
login is needed at all. When the session does expire, the connector logs in with
a **quick-login code** it set on the bank's "create a code" screen right after
the first OTP and remembered (encrypted) in the connection's credentials — only
a brand-new device needs a fresh phone + SMS.

Reality notes (read before relying on it):

* This is automated access to your own account. It is a grey area against the
  bank's terms of service; use it on your own account at your own risk.
* **The selectors/URLs below are best-effort.** The live cabinet's markup is not
  something this code can verify; expect to adjust ``SEL_*``/``URL_*`` against
  the real site. Set ``MONORI_CONNECTOR_DEBUG=1`` to dump a screenshot + HTML at
  every step (``tbank-01-open.png`` …) so the flow can be followed and tuned.

Requires the connector dependencies installed by ``uv sync --group test``.
followed by ``playwright install chromium``.
"""

import contextlib
import logging
import os
import pathlib
import re
import tempfile
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import ClassVar, override
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from monori.server.app.connectors.base import (
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncRow,
    register,
)
from monori.server.app.connectors.diagnostics import log
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities
from monori.server.app.connectors.playwright import (
    Page as _Page,
)
from monori.server.app.connectors.playwright import (
    PlaywrightError,
    PlaywrightTimeoutError,
)
from monori.server.app.connectors.tbank_archive import archive_links
from monori.server.app.connectors.tbank_feed import (
    FeedLimitError,
    FeedUnavailableError,
    MissingScopeError,
    read_feed,
    scope_issue,
)
from monori.server.app.connectors.tbank_feed import check_location as _check_location
from monori.server.app.connectors.tbank_login import LOGIN_EXPIRED, LOGIN_FAILED, TBankLogin
from monori.server.app.connectors.tbank_statement import (
    STATEMENT_INVALID,
    _attach_statement_links,
    _parse_export,
    _range_statement,
    decode_statement,
    statement_header,
)
from monori.server.app.sync_protocol import MAX_BATCH_BYTES

ALL_TIME_START = date(2000, 1, 1)
OPERATIONS_FAILED = "T-Bank could not open the operations export. Check the linked account."
EXPORT_FAILED = "T-Bank did not download the CSV statement. Try a shorter period."
STATEMENT_EMPTY = "TBank returned an empty statement. Check the selected account and export period."


def _epoch_ms(instant: datetime) -> int:
    return (instant - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def range_pilot_capabilities() -> SyncCapabilities | None:
    """Opt in at startup only on an isolated pilot deployment."""
    if os.getenv("MONORI_TBANK_RANGE_PILOT") != "1":
        return None
    return SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"), selection="range", history="unknown", resume="window"
    )


@register
class TBankPlaywrightConnector(TBankLogin):
    """Represent TBankPlaywrightConnector."""

    bank = "tbank"
    kind = "playwright"
    label = "T-Bank (browser sync)"
    debug_name = "tbank"
    checkpoint_login = True
    capabilities = range_pilot_capabilities()
    connection_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(name="phone", label="Phone", required=True),
        ConnectorParam(name="password", label="Password", secret=True, required=True),
    ]
    account_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(
            name="account",
            label="T-Bank account number",
            required=True,
            help="The number from the account's operations link in the cabinet"
            " (/mybank/operations/?account=<id>); the sync pulls exactly that"
            " account.",
        ),
    ]

    def operations_url(self, plan: PullPlan | None = None) -> str:
        """Return operations URL optionally scoped to configured bank account."""
        account = self.account_ref
        if plan is None and not account:
            fallback = self.credentials.get("account")
            account = str(fallback) if fallback is not None else ""
        account = (account or "").strip()
        if plan is not None:
            start, end = plan.period.utc_bounds(plan.capabilities.timezone)
            if not account or start is None:
                msg = "T-Bank period export requires an account and a finite start"
                raise ConnectorError(msg)
            query = urlencode(
                {
                    "account": account,
                    "rangeStart": _epoch_ms(start),
                    "rangeEnd": min(_epoch_ms(end) - 1, _epoch_ms(plan.snapshot_at)),
                },
                quote_via=quote,
            )
            return f"{self.URL_OPERATIONS}?{query}"
        if account:
            return f"{self.URL_OPERATIONS}?account={quote(account, safe='')}"
        return self.URL_OPERATIONS

    def _finish_period_login(self, page: _Page, url: str) -> None:
        """Handle late SSO only if the home screen skipped sign-in altogether."""
        login_routes = ("https://www.tbank.ru/auth/", "https://id.tbank.ru/auth/")
        if page.url.startswith(login_routes):
            for _ in range(10):
                if self.cancelled.is_set():
                    raise PublicConnectorError(OPERATIONS_FAILED)
                self.pause(page, 300)
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                if not page.url.startswith(login_routes):
                    break
        if self._skipped_sign_in and page.url.startswith(login_routes):
            self._skipped_sign_in = False
            self.journey.mark("scope_auth")
            self._drive_sso_login(page)
            if not self.is_logged_in(page) or self.cancelled.is_set():
                raise PublicConnectorError(LOGIN_FAILED)
            self._checkpoint_cookies()
            page.goto(url, wait_until="domcontentloaded")
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)

    def _recover_open(self, page: _Page, url: str, error: Exception) -> None:
        """Recover a failed first navigation only before any credentials were submitted."""
        issue = scope_issue(page.url, url)
        code = re.search(r"net::(ERR_[A-Z_]{1,48})\b", str(error))
        log.info(
            "bank_sync bank=tbank stage=open_error scope=%s code=%s skipped=%d",
            issue or "expected",
            code[1]
            if code
            else "timeout"
            if isinstance(error, PlaywrightTimeoutError)
            else "browser",
            int(self._skipped_sign_in),
        )
        if not self._skipped_sign_in or self.cancelled.is_set():
            raise error
        self._raise_if_auth_error(page)
        self._raise_if_access_denied(page)
        if page.url.startswith(("https://www.tbank.ru/auth/", "https://id.tbank.ru/auth/")):
            self._finish_period_login(page, url)
            _check_location(page, url)
            return
        if issue not in (None, "scope_home") and page.url != "chrome-error://chromewebdata/":
            raise error
        self._skipped_sign_in = False
        self.journey.mark("entry_retry")
        self._login(page)
        if self.cancelled.is_set() or not self.is_logged_in(page):
            raise PublicConnectorError(LOGIN_FAILED)
        self._checkpoint_cookies()
        page.goto(url, wait_until="domcontentloaded")

    def _open_period(self, page: _Page, url: str) -> None:
        """Reopen the original period once after a same-bank detour, before reading rows."""
        try:
            page.goto(url, wait_until="domcontentloaded")
        except PlaywrightError as error:
            self._recover_open(page, url, error)
        self._raise_if_auth_error(page)
        self._raise_if_access_denied(page)
        self._finish_period_login(page, url)
        issue = scope_issue(page.url, url)
        recoverable = ("scope_home", "scope_missing", "scope_path")
        if issue is not None and issue in recoverable:
            self.journey.mark(issue)
            self.pause(page, 1000)
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED)
            if scope_issue(page.url, url) in recoverable:
                self.journey.mark("scope_reopen")
                page.goto(url, wait_until="domcontentloaded")
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
        if failure := scope_issue(page.url, url):
            self.journey.mark(failure)
            if failure == "scope_auth":
                raise PublicConnectorError(LOGIN_EXPIRED)
            _check_location(page, url)

    def _read_operations(self, page: _Page, plan: PullPlan | None, url: str) -> list[SyncRow]:
        """Try the dedicated feed with the original filters before a linkless export."""
        try:
            return read_feed(page, plan, url)
        except FeedUnavailableError:
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED) from None
        _check_location(page, url)
        direct = url.replace(self.URL_OPERATIONS, self.URL_OPERATIONS + "feed/", 1)
        account = (
            (self.account_ref or "").strip() if plan and plan.period.start == ALL_TIME_START else ""
        )
        with archive_links(page, url, account, self.cancelled.is_set) as collect:
            page.goto(direct, wait_until="domcontentloaded")
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if plan and account and (archive := collect()):
                return [
                    row
                    for row in archive
                    if plan.period.contains(date.fromisoformat(row.date[:10]))
                ]
        try:
            return read_feed(page, plan, url)
        except FeedUnavailableError:
            _check_location(page, url)
            logging.getLogger(__name__).warning(
                "T-Bank: no readable feed on either route; using CSV without operation links"
            )
            page.goto(url, wait_until="domcontentloaded")
            _check_location(page, url)
            raise

    def _period_feed(self, page: _Page, plan: PullPlan, url: str) -> list[SyncRow]:
        """Discard a partial feed and restart once after a late filter reset."""
        try:
            return self._read_operations(page, plan, url)
        except MissingScopeError:
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            self.journey.mark("scope_reopen")
            self._open_period(page, url)
            return self._read_operations(page, plan, url)

    def _read_period(self, page: _Page, plan: PullPlan, url: str) -> SyncBatch | None:
        """Restart a transient browser navigation once, never a login or download."""
        for attempt in range(2):
            try:
                self.journey.mark("operations_open")
                account = (
                    (self.account_ref or "").strip() if plan.period.start == ALL_TIME_START else ""
                )
                with archive_links(page, url, account, self.cancelled.is_set) as collect:
                    self._open_period(page, url)
                    self.journey.mark("operations_read")
                    archive = collect() if account else ()
                    if archive:
                        self.journey.mark("feed_transactions")
                        return SyncBatch(
                            window=plan.period,
                            rows=tuple(
                                row
                                for row in archive
                                if plan.period.contains(date.fromisoformat(row.date[:10]))
                            ),
                        )
                    log.info("bank_sync bank=tbank stage=dom_fallback")
                    rows = self._period_feed(page, plan, url)
            except FeedUnavailableError:
                return None
            except PlaywrightError as error:
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                transient = re.search(
                    r"^(?:Page\.goto: )?net::ERR_"
                    r"(?:ABORTED|CONNECTION_RESET|CONNECTION_CLOSED|EMPTY_RESPONSE)\b"
                    r"|^(?:Page\.evaluate: )?Execution context was destroyed\b"
                    r"|^Page\.goto: Navigation to .* is interrupted by another navigation",
                    str(error),
                )
                if not transient or scope_issue(page.url, url) not in (None, "scope_home"):
                    self.journey.mark("browser_error")
                    raise
                self.journey.mark("navigation_interrupted")
                if attempt or self.cancelled.is_set():
                    break
                self.pause(page, 1000)
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                if self.cancelled.is_set() or scope_issue(page.url, url) not in (
                    None,
                    "scope_home",
                ):
                    break
            else:
                self.journey.mark("feed_transactions" if rows else "feed_no_items")
                return SyncBatch(window=plan.period, rows=tuple(rows))
        msg = "T-Bank operations navigation was interrupted. Retry bank sync."
        raise PublicConnectorError(msg)

    @override
    def download_period(self, page: _Page, plan: PullPlan) -> SyncBatch:
        """
        Read a scoped feed or export without claiming verified coverage.
        """
        url = self.operations_url(plan)
        try:
            try:
                batch = self._read_period(page, plan, url)
            except FeedLimitError as limit:
                self.journey.mark("feed_deadline")
                details = tuple(limit.resolved.values())
            else:
                if batch is not None and plan.period.start != ALL_TIME_START:
                    return batch
                details = batch.rows if batch is not None else ()
            _check_location(page, url)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED)
            if details or page.url != url:
                self._open_period(page, url)
            self.journey.mark("operations_export")
            self._open_export(page, url)
        except PlaywrightError:
            self._raise_if_auth_error(page)
            raise PublicConnectorError(OPERATIONS_FAILED) from None
        with tempfile.NamedTemporaryFile(suffix=".csv") as tmp:
            path = pathlib.Path(tmp.name)
            try:
                self._download_csv(page, path, url)
            except PlaywrightError:
                raise PublicConnectorError(EXPORT_FAILED) from None
            if path.stat().st_size > MAX_BATCH_BYTES:
                return SyncBatch(window=plan.period, rows=())
            statement = _range_statement(decode_statement(path.read_bytes()), plan, self.journey)
            if details:
                _attach_statement_links(statement.rows, details)
            log.info(
                "bank_sync bank=tbank stage=statement_links collected=%d matched=%d rows=%d",
                len(details),
                sum(bool(row.bank_operation) for row in statement.rows),
                len(statement.rows),
            )
            return statement

    def _open_export(self, page: _Page, url: str) -> None:
        ready = page.locator(self.SEL_EXPORT_READY).first
        ready.wait_for(state="visible", timeout=self.LOGIN_TIMEOUT_MS)
        _check_location(page, url)
        if page.locator(self.SEL_DIRECT_CSV).count():
            return
        trigger = page.locator(self.SEL_EXPORT_TRIGGER).first
        if trigger.count():
            trigger.click(timeout=self.LOGIN_TIMEOUT_MS)
        else:
            page.locator(self.SEL_DIRECT_CSV).first.wait_for(
                state="visible", timeout=self.LOGIN_TIMEOUT_MS
            )

    def _download_csv(self, page: _Page, path: pathlib.Path, url: str) -> None:
        _check_location(page, url)
        with page.expect_download(timeout=self.LOGIN_TIMEOUT_MS) as dl:
            if not self.click_export_format(page):
                raise PublicConnectorError(EXPORT_FAILED)
        dl.value.save_as(str(path))
        _check_location(page, url)

    @override
    def download_and_parse(self, page: _Page, _since: str | None) -> list[SyncRow]:
        """
        Read operations from the feed with an export fallback.
        """
        url = self.operations_url()
        page.goto(url, wait_until="domcontentloaded")

        with contextlib.suppress(Exception):
            page.wait_for_load_state("networkidle", timeout=self.LOGIN_TIMEOUT_MS)
        self.pause(page, 2_500)
        details: tuple[SyncRow, ...] = ()
        try:
            return self._read_operations(page, None, url)
        except FeedLimitError as limit:
            self.journey.mark("feed_deadline")
            _check_location(page, url)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED) from None
            details = tuple(limit.resolved.values())
            page.goto(url, wait_until="domcontentloaded")
            _check_location(page, url)
        except FeedUnavailableError:
            pass
        self.shot(page, "08-operations")

        self._open_export(page, url)
        self.pause(page, 1_000)
        self.shot(page, "09-export-menu")
        with tempfile.NamedTemporaryFile(suffix=".csv") as tmp:
            path = pathlib.Path(tmp.name)
            self._download_csv(page, path, url)
            text = decode_statement(path.read_bytes())
        rows, errors = _parse_export(text, self.journey, legacy=True)
        if errors:
            reasons = ", ".join(
                f"{reason}: {count}" for reason, count in Counter(e.error for e in errors).items()
            )
            header = statement_header(text)
            columns = f" Columns: {' | '.join(header)}." if header else ""
            message = f"{STATEMENT_INVALID} Invalid rows: {len(errors)} ({reasons}).{columns}"
            raise PublicConnectorError(message)
        if not rows:
            raise PublicConnectorError(STATEMENT_EMPTY)
        result = [row.to_sync_dict() for row in rows]
        if details:
            _attach_statement_links(tuple(result), details)
        return result

    def click_export_format(self, page: _Page) -> bool:
        """Try to choose CSV export in dropdown and report whether it was found."""
        with contextlib.suppress(Exception):
            page.locator(self.SEL_EXPORT_CSV).first.click(timeout=5_000)
            return True
        for label in self.EXPORT_FORMAT_LABELS:
            with contextlib.suppress(Exception):
                page.get_by_text(label, exact=False).first.click(timeout=2_500)
                return True
        return False
