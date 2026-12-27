# Copyright (c) 2026
"""Mount existing Harbor browser layers without ever streaming layer bodies through CI."""

import base64
import http.client
import json
import os
import re
import sys
from http import HTTPStatus
from typing import TypedDict
from urllib.parse import urlencode

HOST = "harbor.socrat.alchemmist.xyz"
SOURCE = "monori-beta/browser-base"


class Layer(TypedDict):
    """Required OCI layer metadata."""

    digest: str
    size: int


class Manifest(TypedDict):
    """Browser-layer inventory consumed during publication."""

    layers: list[Layer]


def mount(pr: str, manifest: Manifest) -> None:
    """Require existing blobs or a server-side mount; never stream a fallback upload."""
    if not re.fullmatch(r"[1-9][0-9]*", pr):
        msg = "Invalid preview number"
        raise ValueError(msg)
    target = f"monori-beta/monori-pr-{pr}"
    query = urlencode(
        [
            ("service", "harbor-registry"),
            ("scope", f"repository:{SOURCE}:pull"),
            ("scope", f"repository:{target}:pull,push"),
        ]
    )
    auth = base64.b64encode(f"{os.environ['USERNAME']}:{os.environ['PASSWORD']}".encode()).decode()
    conn = http.client.HTTPSConnection(HOST, timeout=30)
    try:
        conn.request("GET", f"/service/token?{query}", headers={"Authorization": f"Basic {auth}"})
        response = conn.getresponse()
        if response.status != HTTPStatus.OK:
            msg = f"Harbor token: HTTP {response.status}"
            raise RuntimeError(msg)
        headers = {"Authorization": "Bearer " + json.load(response)["token"]}
        layers = manifest["layers"]
        if not layers:
            msg = "Missing base layers"
            raise ValueError(msg)
        total = 0
        for layer in layers:
            digest = layer["digest"]
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                msg = "Invalid layer digest"
                raise ValueError(msg)
            conn.request("HEAD", f"/v2/{target}/blobs/{digest}", headers=headers)
            response = conn.getresponse()
            response.read()
            if response.status == HTTPStatus.NOT_FOUND:
                args = urlencode({"mount": digest, "from": SOURCE})
                conn.request("POST", f"/v2/{target}/blobs/uploads/?{args}", headers=headers)
                response = conn.getresponse()
                response.read()
                if response.status != HTTPStatus.CREATED:
                    msg = f"Mount refused: HTTP {response.status}; not uploading base"
                    raise RuntimeError(msg)
            elif response.status != HTTPStatus.OK:
                msg = f"Base layer lookup: HTTP {response.status}"
                raise RuntimeError(msg)
            total += layer["size"]
        sys.stdout.write(
            f"Reused {len(layers)} browser base layers ({total} bytes); no layer bodies sent\n"
        )
    finally:
        conn.close()


if __name__ == "__main__":
    mount(os.environ["PR"], json.load(sys.stdin))
