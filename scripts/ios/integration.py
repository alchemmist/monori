"""Run the Swift session tests against an isolated loopback Monori server."""

import os
import secrets
import socket
import subprocess
import tempfile
import threading
from pathlib import Path

import uvicorn


def main() -> None:
    with tempfile.TemporaryDirectory() as root, socket.socket() as listener:
        for name in list(os.environ):
            if name.startswith("MONORI_"):
                del os.environ[name]
        os.environ["MONORI_DB"] = str(Path(root) / "test.db")
        os.environ["MONORI_AUTH_SECRET"] = secrets.token_hex(32)
        from monori.server.app import db
        from monori.server.app.main import app

        db.connect().close()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        config = uvicorn.Config(app, lifespan="off", access_log=False, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                if not thread.is_alive():
                    msg = "Loopback server exited during startup"
                    raise RuntimeError(msg)
                thread.join(timeout=0.1)
            else:
                msg = "Loopback server did not start"
                raise TimeoutError(msg)
            subprocess.run(
                ["swift", "test", "--package-path", "mobile/ios", "--filter", "localLedger"],
                env={**os.environ, "MONORI_TEST_PORT": str(port)},
                check=True,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
