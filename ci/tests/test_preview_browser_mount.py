# Copyright (c) 2026
import http.client
import io
import tomllib
from http import HTTPStatus
from pathlib import Path
from unittest.mock import Mock

import pytest
from scripts.preview import mount_browser_base as browser

DIGEST = "sha256:" + "a" * 64
MANIFEST: browser.Manifest = {"layers": [{"digest": DIGEST, "size": 1048576}]}


@pytest.mark.parametrize(
    ("head", "post", "accepted"),
    [
        (HTTPStatus.OK, None, True),
        (HTTPStatus.NOT_FOUND, HTTPStatus.CREATED, True),
        (HTTPStatus.NOT_FOUND, HTTPStatus.ACCEPTED, False),
        (HTTPStatus.FORBIDDEN, None, False),
    ],
)
def test_only_server_side_layer_reuse(
    monkeypatch: pytest.MonkeyPatch, head: int, post: int | None, *, accepted: bool
) -> None:
    connection = Mock()
    token = Mock(status=HTTPStatus.OK, read=io.BytesIO(b'{"token":"fixture"}').read)
    responses = [token, Mock(status=head)]
    if post is not None:
        responses.append(Mock(status=post))
    connection.getresponse.side_effect = responses
    monkeypatch.setattr(http.client, "HTTPSConnection", lambda *_a, **_kw: connection)
    monkeypatch.setenv("USERNAME", "fixture")
    monkeypatch.setenv("PASSWORD", "fixture")
    if accepted:
        browser.mount("833", MANIFEST)
    else:
        with pytest.raises(RuntimeError):
            browser.mount("833", MANIFEST)
    calls = connection.request.call_args_list
    assert [c.args[0] for c in calls] == ["GET", "HEAD", *(["POST"] if post else [])]
    assert all(len(c.args) == 2 and "body" not in c.kwargs for c in calls)
    assert all(c.args[1].startswith("/v2/monori-beta/monori-pr-833/") for c in calls[1:])
    connection.close.assert_called_once()


def test_browser_image_tracks_workspace_lock() -> None:
    lock = tomllib.loads(Path("uv.lock").read_text())
    (version,) = (p["version"] for p in lock["package"] if p["name"] == "playwright")
    assert f" playwright=={version} " in Path("deploy/beta/Dockerfile.browsers").read_text()
