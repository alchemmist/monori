# Copyright (c) 2026
"""
Optional write-only, encrypted storage for masked browser previews.
"""

import hashlib
import io
import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from uuid import UUID

from cryptography.fernet import Fernet
from minio import Minio
from minio.error import MinioException
from urllib3 import PoolManager, Timeout
from urllib3.exceptions import HTTPError

from monori.server.app.connectors.preview import preview_cipher

_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preview-store")
_capacity = threading.BoundedSemaphore(8)
_log = logging.getLogger("uvicorn.error.monori")


class PreviewStorageError(Exception):
    """
    Storage failed without propagating provider details to the client.
    """


def store_preview(run: UUID, image: bytes) -> Future[bool] | None:
    """
    Queue ciphertext for a single bounded writer to preserve overwrite order.
    """
    endpoint = os.environ.get("MONORI_PREVIEW_S3_ENDPOINT")
    if not endpoint or not preview_cipher():
        return None
    if not _capacity.acquire(blocking=False):
        raise PreviewStorageError
    try:
        encrypted = Fernet(os.environ["MONORI_PREVIEW_STORAGE_KEY"]).encrypt(image)
        return _writer.submit(_upload, run, encrypted)
    except (KeyError, RuntimeError, ValueError):
        _capacity.release()
        raise PreviewStorageError from None


def _upload(run: UUID, encrypted: bytes) -> bool:
    try:
        client = Minio(
            os.environ["MONORI_PREVIEW_S3_ENDPOINT"],
            access_key=os.environ["MONORI_PREVIEW_S3_ACCESS"],
            secret_key=os.environ["MONORI_PREVIEW_S3_SECRET"],
            region="us-east-1",
            secure=False,
            http_client=PoolManager(timeout=Timeout(total=4), retries=False),
        )
        key = "v1/" + hashlib.sha256(run.bytes).hexdigest()
        client.put_object("monori-bank-previews", key, io.BytesIO(encrypted), len(encrypted))
    except (HTTPError, KeyError, MinioException, OSError, ValueError):
        _log.warning("bank_preview stage=upload_failed")
        return False
    finally:
        _capacity.release()
    return True
