"""Serve the real application with a disposable SQLite database for Ledger XCUITest."""

import os
import secrets
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn


def main() -> None:
    root = Path(sys.argv[1]).resolve(strict=True)
    for key in list(os.environ):
        if key.startswith("MONORI_"):
            del os.environ[key]
    os.environ["MONORI_DB"] = str(root / "ledger.sqlite")
    os.environ["MONORI_AUTH_SECRET"] = secrets.token_hex(32)
    from fastapi import Request, Response

    from monori.server.app import db
    from monori.server.app.main import app

    @app.middleware("http")
    async def report_status(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        print(f"Synthetic HTTPS {request.method}: {response.status_code}", flush=True)
        return response

    db.connect().close()
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=49241,
        ssl_keyfile=str(root / "key.pem"),
        ssl_certfile=str(root / "cert.pem"),
        lifespan="off",
        access_log=False,
    )


if __name__ == "__main__":
    main()
