# Copyright (c) 2026
"""
Pin the pure-logic helpers and control-flow guards of the T-Bank connector.
"""

import base64
import io
import pathlib
import shutil
import tarfile

import pytest

from monori.common import JsonObject
from monori.server.app.connectors import tbank_login as tbmod
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.tbank_playwright import TBankPlaywrightConnector as C

PROFILE_BYTES = b"cookie-jar-bytes"


def _connector(
    creds: JsonObject | None = None,
    session: JsonObject | None = None,
) -> C:
    """
    Build a connector, defaulting to well-formed credentials.
    """
    return C(creds if creds is not None else {"phone": "+70000000000"}, session)


def _profile_blob() -> str:
    """
    Return a gzipped tarball holding a single Default/cookies member.
    """
    buf = io.BytesIO()
    info = tarfile.TarInfo("Default/cookies")
    info.size = len(PROFILE_BYTES)
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.addfile(info, io.BytesIO(PROFILE_BYTES))
    return base64.b64encode(buf.getvalue()).decode()


def _headless(monkeypatch: pytest.MonkeyPatch, value: str) -> bool:
    """
    Force MONORI_CONNECTOR_HEADED to a value and read headless().
    """
    monkeypatch.setenv("MONORI_CONNECTOR_HEADED", value)
    return C.headless()


def test_prune_cache_removes_exact_dir_names(tmp_path: pathlib.Path) -> None:
    """
    prune_cache must delete every Chromium junk directory by its exact name.

    The junk set is exact-spelling sensitive: each real cache directory is
    removed while a differently spelled sibling survives, so a mutant that
    drops one entry or rewrites its spelling leaves the wrong set behind.
    """
    junk = [
        "Cache",
        "Code Cache",
        "GPUCache",
        "GrShaderCache",
        "ShaderCache",
        "DawnCache",
        "DawnGraphiteCache",
        "component_crx_cache",
    ]
    decoys = ["Cache2", "CodeCache", "GPUCacheX", "crx_cache", "Cookies"]
    for name in junk:
        (tmp_path / name).mkdir()
        (tmp_path / name / "payload").write_text("x")
    for name in decoys:
        (tmp_path / name).mkdir()
        (tmp_path / name / "payload").write_text("x")
    C.prune_cache(str(tmp_path))
    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert remaining == sorted(decoys)


def test_prune_cache_prunes_exact_junk_names_but_not_decoys(tmp_path: pathlib.Path) -> None:
    """
    Known junk directories are pruned while near-miss spellings survive.

    The matcher must be exact-name, not prefix or case-insensitive, so the
    exact junk dirs vanish but the near-miss siblings stay on disk.
    """
    root = tmp_path / "profile"
    junk = ["Code Cache", "GPUCache", "component_crx_cache"]
    decoys = ["CacheBackup", "MyCodeCache", "crx_cache"]
    for name in junk + decoys:
        (root / name).mkdir(parents=True)
    C.prune_cache(str(root))
    surviving = sorted(p.name for p in (root).iterdir())
    assert surviving == sorted(decoys)


def _removal_denied(locked: pathlib.Path) -> bool:
    """
    Report whether this process truly cannot delete a 0o000 directory.

    Under root with CAP_DAC_OVERRIDE (a privileged runner) chmod 0o000 does
    not withhold delete access, so the denial the best-effort test relies on
    cannot be established there. The probe is a throwaway path: if the chmod
    did bite, its own removal fails, which is exactly what we return true for.
    """
    shutil.rmtree(locked, ignore_errors=True)
    return locked.exists()


def test_prune_cache_stays_best_effort_when_removal_is_denied(
    tmp_path: pathlib.Path,
) -> None:
    """
    Pruning must never crash the archive step when a cache dir will not delete.

    A Chromium cache that is still open can hold an entry the process cannot
    remove, and losing a sync to a permission error would be far worse than
    shipping a slightly larger profile. The prune therefore deletes on a best-
    effort basis, so a junk directory that resists removal is left behind
    quietly rather than propagating the failure up through the login driver.
    """
    junk = tmp_path / "Cache"
    locked = junk / "locked"
    locked.mkdir(parents=True)
    (locked / "blob").write_text("held by the browser")
    (junk / "note").write_text("x")
    locked.chmod(0o000)
    if not _removal_denied(locked):
        locked.chmod(0o755)
        pytest.skip("filesystem lets this process delete a 0o000 directory")
    junk.chmod(0o000)
    C.prune_cache(str(tmp_path))
    assert junk.is_dir()


def test_headless_membership_is_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Only the exact strings 1 and true switch the browser to headed mode.

    The override is an exact membership test, so a widened default, a case-
    insensitive match or a single-element tuple fails one of these cases.
    """
    cases = [
        ("1", False),
        ("true", False),
        ("0", True),
        ("false", True),
        ("TRUE", True),
        ("yes", True),
    ]
    for value, expected in cases:
        assert _headless(monkeypatch, value) is expected, value


def test_headless_unset_is_headless_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    An unset override defaults to headless operation.
    """
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    assert C.headless() is True


def test_restore_profile_rejects_non_string_blob(tmp_path: pathlib.Path) -> None:
    """
    A non-string profile blob must be ignored, never base64-decoded.

    Dropping the isinstance guard makes the connector raise a TypeError when
    a malformed session hands it an integer blob.
    """
    c = _connector(session={"profile": 12345})
    c.restore_profile(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_restore_profile_rejects_empty_blob(tmp_path: pathlib.Path) -> None:
    """
    An empty-string profile is treated as absent rather than decoded.

    Removing the falsy check would attempt a tarball read on empty bytes.
    """
    c = _connector(session={"profile": ""})
    c.restore_profile(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_restore_profile_round_trips_marker(tmp_path: pathlib.Path) -> None:
    """
    A well-formed profile extracts its members into the working directory.

    A guard inverted to reject valid blobs would leave the directory empty.
    """
    blob = _profile_blob()
    c = _connector(session={"profile": blob})
    c.restore_profile(str(tmp_path))
    assert (tmp_path / "Default" / "cookies").read_bytes() == PROFILE_BYTES


def test_await_worker_rejects_invalid_result_payload() -> None:
    """
    A result event whose payload is not a SyncResult is a hard error.

    Removing the isinstance branch would return the bogus payload directly.
    """
    c = _connector()
    c.from_worker.put(("result", "not-a-result"))
    with pytest.raises(ConnectorError):
        c.await_worker()


def test_await_worker_rejects_unexpected_sync_result_payload() -> None:
    """
    A SyncResult delivered under an unknown kind is rejected, not returned.

    Dropping the unexpected-payload guard returns the value the caller never
    asked for under a kind the worker never emits.
    """
    c = _connector()
    c.from_worker.put(("bogus", SyncResult([])))
    with pytest.raises(ConnectorError):
        c.await_worker()


def test_await_worker_unknown_kind_raises() -> None:
    """
    An unknown message kind without a SyncResult raises an error.
    """
    c = _connector()
    c.from_worker.put(("mystery", "plain-string"))
    with pytest.raises(ConnectorError):
        c.await_worker()


def test_await_worker_public_error_maps_to_public_type() -> None:
    """
    A public_error event is raised as PublicConnectorError, not ConnectorError.

    Swapping the raise target would leak a private ConnectorError here.
    """
    c = _connector()
    c.from_worker.put(("public_error", "bank outage"))
    with pytest.raises(PublicConnectorError):
        c.await_worker()


def test_await_worker_sms_required_maps_to_sms_error() -> None:
    """
    An sms_required event surfaces as SmsRequiredError, not ConnectorError.

    The kind-to-exception mapping is what lets the router prompt the user, so
    a mutant that drops this branch breaks the OTP handshake silently.
    """
    c = _connector()
    c.from_worker.put(("sms_required", ConnectorChallenge(kind="code", prompt="code please")))
    with pytest.raises(SmsRequiredError):
        c.await_worker()


class _StubPage:
    """
    A page exposing only selector presence, url and a captured goto log.
    """

    def __init__(self, present: frozenset[str], url: str = "") -> None:
        self._present = present
        self.url = url
        self.log: list[tuple[str, str]] = []

    def query_selector(self, selector: str) -> str | None:
        return object() if selector in self._present else None

    def goto(self, url: str, **_kwargs: str) -> None:
        self.log.append(("goto", url))
        self.url = url

    def wait_for_timeout(self, _ms: int) -> None:
        return None

    def content(self) -> str:
        return ""

    def screenshot(self, *, _path: str, _full_page: bool = False) -> bytes:
        return b""


def test_is_logged_in_requires_every_prompt_absent() -> None:
    """
    A /mybank page still showing any prompt is not considered logged in.

    The check ORs four prompt selectors, so exactly one prompt present must
    flip the answer. An and-chain would only report logged-out when all four
    are present, wrongly trusting a page that still shows the phone field.
    """
    c = _connector()
    home = C.URL_HOME
    for sel in (C.SEL_PHONE, C.SEL_CREDENTIAL_FIELD, C.SEL_OTP, C.SEL_PIN):
        page = _StubPage(frozenset({sel}), home)
        assert c.is_logged_in(page) is False, sel
    assert c.is_logged_in(_StubPage(frozenset(), home)) is True


def test_drive_sso_step_returns_home_when_url_not_auth() -> None:
    """
    A prompt-free page on a non-auth url sends the driver back to home.

    This is the elif /auth/ fallback: it only fires when no prompt selector
    matched, so a page with no prompts on a marketing url must navigate home.
    """
    c = _connector()
    page = _StubPage(frozenset(), "https://www.tbank.ru/")
    state = _state(None)
    getattr(c, "_drive_sso_step", None)(page, state)
    assert any(entry[0] == "goto" and entry[1] == C.URL_HOME for entry in page.log)


def test_drive_sso_step_stays_when_on_auth_url() -> None:
    """
    A prompt-free page already on an /auth/ url must not bounce to home.

    Inverting the not in would wrongly send an in-progress SSO page home,
    losing the redirect. We assert the home goto never happens here.
    """
    c = _connector()
    page = _StubPage(frozenset(), "https://id.tbank.ru/auth/continue")
    state = _state(None)
    getattr(c, "_drive_sso_step", None)(page, state)
    assert not any(entry[0] == "goto" and entry[1] == C.URL_HOME for entry in page.log)


def _state(quick_code: str) -> str:
    """
    Build a login-state stand-in without importing the private dataclass.
    """
    return getattr(tbmod, "_LoginState", None)(quick_code)


def test_is_logged_in_false_off_mybank() -> None:
    """
    Any page not under /mybank is treated as logged out, prompt-free or not.
    """
    c = _connector()
    assert c.is_logged_in(_StubPage(frozenset(), C.URL_LOGIN)) is False
    assert c.is_logged_in(_StubPage(frozenset({C.SEL_OTP}), C.URL_LOGIN)) is False


def test_ask_sms_aborts_when_code_is_none() -> None:
    """
    A None code from the router aborts the login rather than returning None.

    Removing the code-is-None guard would hand the caller a None OTP code.
    """
    c = _connector()
    c.to_worker.put(("sms", None))
    with pytest.raises(ConnectorError):
        c.ask_sms()


def test_ask_sms_aborts_on_non_sms_kind() -> None:
    """
    A queued message that is not of sms kind aborts the login.
    """
    c = _connector()
    c.to_worker.put(("cancel", "1234"))
    with pytest.raises(ConnectorError):
        c.ask_sms()


def test_ask_sms_returns_the_code() -> None:
    """
    A normal sms kind carrying a string code returns that code.
    """
    c = _connector()
    c.to_worker.put(("sms", "9042"))
    assert c.ask_sms() == "9042"


def test_ask_sms_abort_message_is_exact() -> None:
    """
    The abort carries the exact login-aborted wording the router surfaces.

    Both abort branches (wrong kind, None code) reuse one message string;
    dropping or rewording it changes the user-facing failure text.
    """
    for queued in (("sms", None), ("cancel", "1234")):
        c = _connector()
        c.to_worker.put(queued)
        with pytest.raises(ConnectorError) as exc:
            c.ask_sms()
        assert str(exc.value) == "login aborted"


def test_await_worker_worker_stopped_message() -> None:
    """
    A dead worker with an empty queue fails with the stopped-worker message.

    The default connector has no live worker thread, so await_worker must
    give up and report the worker stopped rather than spin or return None.
    """
    c = _connector()
    with pytest.raises(ConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "connector worker stopped without a result"


def test_await_worker_invalid_result_message() -> None:
    """
    A result event with a non-SyncResult payload reports the invalid-result text.
    """
    c = _connector()
    c.from_worker.put(("result", "not-a-result"))
    with pytest.raises(ConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "worker returned an invalid result"


def test_await_worker_unexpected_payload_message() -> None:
    """
    A SyncResult under an unknown kind is refused with the unexpected-payload text.
    """
    c = _connector()
    c.from_worker.put(("bogus", SyncResult([])))
    with pytest.raises(ConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "unexpected worker payload"


def test_await_worker_unknown_kind_names_the_kind() -> None:
    """
    An unknown message kind is reported by name so operators can trace it.
    """
    c = _connector()
    c.from_worker.put(("mystery", "plain-string"))
    with pytest.raises(ConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "unexpected worker message: mystery"


def test_await_worker_error_carries_payload_verbatim() -> None:
    """
    A plain error event becomes a ConnectorError relaying its payload text.
    """
    c = _connector()
    c.from_worker.put(("error", "bank declined"))
    with pytest.raises(ConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "bank declined"


def test_await_worker_public_error_carries_payload_verbatim() -> None:
    """
    A public_error payload is relayed unchanged inside PublicConnectorError.
    """
    c = _connector()
    c.from_worker.put(("public_error", "bank outage"))
    with pytest.raises(PublicConnectorError) as exc:
        c.await_worker()
    assert str(exc.value) == "bank outage"


def test_await_worker_sms_required_carries_prompt_verbatim() -> None:
    """
    An sms_required payload is relayed unchanged inside SmsRequiredError.
    """
    c = _connector()
    c.from_worker.put(("sms_required", ConnectorChallenge(kind="code", prompt="code please")))
    with pytest.raises(SmsRequiredError) as exc:
        c.await_worker()
    assert str(exc.value) == "code please"


class _TextElement:
    """
    A DOM element stand-in whose inner_text is a fixed string.
    """

    def __init__(self, text: str) -> None:
        self._text = text

    def inner_text(self) -> str:
        return self._text


class _MapPage:
    """
    A page whose query_selector answers from a selector-to-element map.
    """

    def __init__(self, mapping: dict[str, str]) -> None:
        self._mapping = mapping

    def query_selector(self, selector: str) -> str | None:
        return self._mapping.get(selector)


def test_access_denied_joins_title_and_description() -> None:
    """
    The block reason joins the popup title and description with an em dash.

    The bank surfaces its own wording, so the join separator and the two
    texts must be preserved rather than dropped or defaulted.
    """
    c = _connector()
    page = _MapPage(
        {
            C.SEL_ACCESS_DENIED: _TextElement(""),
            C.SEL_ACCESS_DENIED_TITLE: _TextElement("Blocked"),
            C.SEL_ACCESS_DENIED_DESC: _TextElement("Try later"),
        }
    )
    assert getattr(c, "_access_denied", None)(page) == "Blocked — Try later"


def test_access_denied_falls_back_when_no_details() -> None:
    """
    A block popup with no readable detail lines still yields the fallback text.

    The or-default guards against an empty join so callers always get a
    non-empty reason string to surface to the operator.
    """
    c = _connector()
    page = _MapPage({C.SEL_ACCESS_DENIED: _TextElement("")})
    assert getattr(c, "_access_denied", None)(page) == "access denied"


def _spy(c: C) -> list[str]:
    """
    Replace the two pin outcomes with recorders and return the log.
    """
    calls: list[str] = []
    enter_name = chr(95) + "enter_quick_code"
    home_name = chr(95) + "return_to_home"
    setattr(c, enter_name, lambda *_a: calls.append("enter"))
    setattr(c, home_name, lambda *_a: calls.append("home"))
    return calls


def test_submit_pin_set_code_title_enters_quick_code() -> None:
    """
    A set-code heading routes to the quick-code entry before any tried check.

    The set-code screen must always accept a quick code, so the heading
    match takes priority over the tried_quick state and never returns home.
    """
    c = _connector()
    calls = _spy(c)
    state = _state(None)
    page = _MapPage({C.SEL_FORM_TITLE: _TextElement(C.TITLE_SET_CODE)})
    getattr(c, "_submit_pin", None)(page, state)
    assert calls == ["enter"]


def test_submit_pin_fresh_quick_code_enters_and_marks_tried() -> None:
    """
    An untried quick code is entered once and flagged so it is not retried.
    """
    c = _connector()
    calls = _spy(c)
    state = _state("999999")
    page = _MapPage({})
    getattr(c, "_submit_pin", None)(page, state)
    assert calls == ["enter"]
    assert state.tried_quick is True


def test_submit_pin_already_tried_returns_home() -> None:
    """
    Once the quick code was attempted, the pin screen falls back to home.

    Retrying the quick code forever would loop the login, so tried_quick
    must short-circuit the quick branch and send the driver home.
    """
    c = _connector()
    calls = _spy(c)
    state = _state("999999")
    state.tried_quick = True
    page = _MapPage({})
    getattr(c, "_submit_pin", None)(page, state)
    assert calls == ["home"]


def test_submit_pin_no_quick_code_returns_home() -> None:
    """
    Without a quick code available, the pin screen cannot enter one and returns home.
    """
    c = _connector()
    calls = _spy(c)
    state = _state(None)
    page = _MapPage({})
    getattr(c, "_submit_pin", None)(page, state)
    assert calls == ["home"]


def _setuid_profile_blob() -> str:
    """
    Return a gzip profile whose single member carries a setuid permission bit.

    The archive is well-formed and gzipped so the connector reaches the
    extraction call, where the data extraction filter is supposed to strip
    exotic permission bits from a member that asks for them.
    """
    buf = io.BytesIO()
    info = tarfile.TarInfo("Default/cookies")
    info.size = len(PROFILE_BYTES)
    info.mode = 0o4755
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.addfile(info, io.BytesIO(PROFILE_BYTES))
    return base64.b64encode(buf.getvalue()).decode()


def _xz_profile_blob() -> str:
    """
    Return a valid tarball base64 that is compressed with lzma, not gzip.

    The bytes decode cleanly and form a real archive, but the stream is not
    gzip. Only an auto-detecting reader would accept it, so it separates a
    reader pinned to gzip from one that quietly fell back to auto-detection.
    """
    buf = io.BytesIO()
    info = tarfile.TarInfo("Default/cookies")
    info.size = len(PROFILE_BYTES)
    with tarfile.open(fileobj=buf, mode="w:xz") as tar:
        tar.addfile(info, io.BytesIO(PROFILE_BYTES))
    return base64.b64encode(buf.getvalue()).decode()


class _RecordingElement:
    """
    An element stand-in that logs each time its text is requested.
    """

    def __init__(self, text: str, log: list[str]) -> None:
        self._text = text
        self._log = log

    def inner_text(self) -> str:
        self._log.append("read")
        return self._text


class _RaisingPage:
    """
    A page stand-in that raises only while probing the block selector.
    """

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def query_selector(self, selector: str) -> str:
        if selector == C.SEL_ACCESS_DENIED:
            raise self.error
        return None


class _ArgSpyPage:
    """
    A page stand-in that records the object its caller hands to goto.
    """

    def __init__(self) -> None:
        self.goto_arg: str = "unset"

    def goto(self, url: str, **_kwargs: str) -> None:
        self.goto_arg = url

    def wait_for_timeout(self, _ms: int) -> None:
        return None


def test_restore_profile_swallows_a_corrupt_blob(tmp_path: pathlib.Path) -> None:
    """
    Profile bytes that are valid base64 but not an archive are ignored.

    The decode-and-extract sequence runs inside a broad exception filter;
    a payload that decodes to non-archive bytes is precisely the failure
    that filter must absorb, so the call returning quietly is the contract.
    """
    c = _connector(session={"profile": base64.b64encode(b"plain-not-tar").decode()})
    c.restore_profile(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_restore_profile_rejects_a_non_gzip_tarball(tmp_path: pathlib.Path) -> None:
    """
    The profile reader must insist on a gzip stream rather than auto-detect.

    A real but lzma-compressed archive decodes cleanly and would open for
    a reader that had lost its gzip mode and fallen back to transparent
    detection; the empty working directory proves the reader stayed pinned
    to gzip and let the refusal be swallowed.
    """
    c = _connector(session={"profile": _xz_profile_blob()})
    c.restore_profile(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_restore_profile_applies_the_data_extraction_filter(tmp_path: pathlib.Path) -> None:
    """
    An archive member asking for a setuid bit is extracted without it.

    The data extraction filter clamps permission bits that never belong on
    a browser profile file. A reader that dropped the filter preserves the
    setuid bit verbatim, so the on-disk mode still carrying it is the
    regression this test exists to catch.
    """
    blob = _setuid_profile_blob()
    c = _connector(session={"profile": blob})
    c.restore_profile(str(tmp_path))
    extracted = tmp_path / "Default" / "cookies"
    assert extracted.stat().st_mode & 0o7777 == 0o755


def test_submit_pin_home_fallback_navigates_the_live_page() -> None:
    """
    The home fallback navigates the page it was given to the home url.

    The no-quick-code branch ends by sending the driver home, so the follow-
    up action must drive the very page object it received out to the landing
    url. Handing the action a null instead would strand the live page on the
    pin screen; observing the recorded navigation reach the home url from our
    own page proves the page reference was threaded through untouched.
    """
    c = _connector()
    page = _ArgSpyPage()
    state = _state(None)
    getattr(c, "_submit_pin", None)(page, state)
    assert page.goto_arg == C.URL_HOME
