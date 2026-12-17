# Copyright (c) 2026
"""
Exercise the write-only boundary without a bank or object store.
"""

import io
from threading import BoundedSemaphore, Event
from unittest.mock import patch
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet, InvalidToken

from monori.server.app import preview_storage


def test_preview_storage_is_separate_from_local_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_BANK_PREVIEW_KEY", raising=False)
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_KEY", "fixture")
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_UNMASKED", "1")
    monkeypatch.setenv("MONORI_PREVIEW_S3_ENDPOINT", "fixture.invalid")
    with patch.object(preview_storage, "Minio") as client:
        preview_storage.store_preview(uuid4(), b"local")
        client.assert_not_called()


def test_one_encrypted_object_per_run(monkeypatch: pytest.MonkeyPatch) -> None:
    transport, storage = Fernet.generate_key(), Fernet.generate_key()
    monkeypatch.setenv("MONORI_BANK_PREVIEW_KEY", transport.decode())
    monkeypatch.setenv("MONORI_PREVIEW_S3_ENDPOINT", "fixture.invalid")
    monkeypatch.setenv("MONORI_PREVIEW_STORAGE_KEY", storage.decode())
    monkeypatch.setenv("MONORI_PREVIEW_S3_ACCESS", "writer")
    monkeypatch.setenv("MONORI_PREVIEW_S3_SECRET", "fixture")
    first = uuid4()
    with (
        patch.object(preview_storage, "Minio") as client,
        patch.object(preview_storage, "PoolManager") as pool,
        patch.object(preview_storage, "Timeout") as timeout,
    ):
        put = client.return_value.put_object
        paths = []
        for run in (first, first, uuid4()):
            saved = preview_storage.store_preview(run, b"sample")
            assert saved
            assert saved.result(timeout=3)
            timeout.assert_called_with(total=4)
            pool.assert_called_with(timeout=timeout.return_value, retries=False)
            client.assert_called_with(
                "fixture.invalid",
                access_key="writer",
                secret_key="fixture",
                region="us-east-1",
                secure=False,
                http_client=pool.return_value,
            )
            bucket, key, stream, length = put.call_args.args
            assert bucket == "monori-bank-previews"
            assert key.startswith("v1/")
            assert run.hex not in key
            paths.append(key)
            data = stream.read()
            assert len(data) == length
            assert Fernet(storage).decrypt(data) == b"sample"
            with pytest.raises(InvalidToken):
                Fernet(transport).decrypt(data)
        assert paths[0] == paths[1] != paths[2]
        put.side_effect = OSError("private provider detail")
        failed = preview_storage.store_preview(first, b"sample")
        assert failed
        assert not failed.result(timeout=3)


def test_busy_storage_does_not_block_display_or_reorder_refreshes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_BANK_PREVIEW_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("MONORI_PREVIEW_S3_ENDPOINT", "fixture.invalid")
    monkeypatch.setenv("MONORI_PREVIEW_S3_ACCESS", "writer")
    monkeypatch.setenv("MONORI_PREVIEW_S3_SECRET", "fixture")
    cipher = Fernet.generate_key()
    monkeypatch.setenv("MONORI_PREVIEW_STORAGE_KEY", cipher.decode())
    monkeypatch.setattr(preview_storage, "_capacity", BoundedSemaphore(2))
    run = uuid4()
    started, release = Event(), Event()
    seen: list[bytes] = []

    def upload(_bucket: str, _key: str, stream: io.BytesIO, _length: int) -> None:
        started.set()
        assert release.wait(3)
        seen.append(Fernet(cipher).decrypt(stream.read()))

    with patch.object(preview_storage, "Minio") as client:
        client.return_value.put_object.side_effect = upload
        first = preview_storage.store_preview(run, b"first")
        try:
            assert first
            assert started.wait(1)
            assert not first.done()
            second = preview_storage.store_preview(run, b"second")
            assert second
            assert not second.done()
            with pytest.raises(preview_storage.PreviewStorageError):
                preview_storage.store_preview(run, b"third")
        finally:
            release.set()
        assert first.result(timeout=3)
        assert second.result(timeout=3)
        assert seen == [b"first", b"second"]
