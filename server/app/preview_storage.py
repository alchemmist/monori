# Copyright (c) 2026
"""
Optional write-only, encrypted storage for masked browser previews.
"""

import hashlib
import io
import os
from uuid import UUID

from cryptography.fernet import Fernet
from minio import Minio
from minio.error import MinioException
from urllib3 import PoolManager, Timeout
from urllib3.exceptions import HTTPError

from monori.server.app.connectors.preview import preview_cipher


class PreviewStorageError(Exception):
    """
    Storage failed without propagating provider details to the client.
    """


def store_preview(run: UUID, image: bytes) -> None:
    """
    Replace one opaque object per run. RustFS expires the unversioned prefix after one day.
    """
    endpoint = os.environ.get("MONORI_PREVIEW_S3_ENDPOINT")
    if not endpoint or not preview_cipher():
        return
    try:
        encrypted = Fernet(os.environ["MONORI_PREVIEW_STORAGE_KEY"]).encrypt(image)
        client = Minio(
            endpoint,
            access_key=os.environ["MONORI_PREVIEW_S3_ACCESS"],
            secret_key=os.environ["MONORI_PREVIEW_S3_SECRET"],
            region="us-east-1",
            secure=False,
            http_client=PoolManager(timeout=Timeout(total=4), retries=False),
        )
        key = "v1/" + hashlib.sha256(run.bytes).hexdigest()
        client.put_object("monori-bank-previews", key, io.BytesIO(encrypted), len(encrypted))
    except (HTTPError, KeyError, MinioException, OSError, ValueError):
        raise PreviewStorageError from None
