# Copyright (c) 2026
"""Persist browser profiles without disposable caches or injected trust stores."""

import base64
import io
import logging
import os
import pathlib
import shutil
import tarfile

from monori.common import JsonValue


def restore_profile(blob: JsonValue, work_dir: str) -> None:
    """
    Restore the saved Chromium profile.
    """
    if not isinstance(blob, str) or not blob:
        return
    try:
        raw = base64.b64decode(blob)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            archive.extractall(work_dir, filter="data")
    except (EOFError, OSError, ValueError, tarfile.TarError):
        logging.getLogger(__name__).warning(
            "Saved browser profile could not be restored; login may be required"
        )


def archive_profile(work_dir: str, *, remove_trust_store: bool) -> str:
    """
    Archive the Chromium profile for encrypted session storage.
    """
    if remove_trust_store:
        (pathlib.Path(work_dir) / "cert9.db").unlink(missing_ok=True)
    prune_cache(work_dir)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(work_dir, arcname=".")
    return base64.b64encode(buffer.getvalue()).decode()


def prune_cache(work_dir: str) -> None:
    """
    Remove disposable Chromium caches before archiving a profile.
    """
    junk = {
        "Cache",
        "cache2",
        "startupCache",
        "Code Cache",
        "GPUCache",
        "GrShaderCache",
        "ShaderCache",
        "DawnCache",
        "DawnGraphiteCache",
        "component_crx_cache",
    }
    for root, dirs, _files in os.walk(work_dir):
        for directory in list(dirs):
            if directory in junk:
                shutil.rmtree(pathlib.Path(root) / directory, ignore_errors=True)
                dirs.remove(directory)
