# Copyright (c) 2026
"""
Exercise the write-only boundary without a bank or object store.
"""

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
            preview_storage.store_preview(run, b"sample")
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
        with pytest.raises(preview_storage.PreviewStorageError) as failure:
            preview_storage.store_preview(first, b"sample")
        assert "private" not in str(failure.value)
