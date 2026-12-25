"""Check the image entrypoint and its bundled SQLite helper without network access."""

import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


def check_health(process):
    """Wait for the packaged server to report health."""
    # Emulated ARM startup shares CPU with the other platform builds.
    deadline = time.monotonic() + 120
    while process.poll() is None and time.monotonic() < deadline:
        connection = http.client.HTTPConnection(
            "127.0.0.1",
            int(os.environ["API_ADAPTER_PORT"]),
            timeout=1,
        )
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            body = response.read()
        except (OSError, http.client.HTTPException):
            time.sleep(0.25)
            continue
        finally:
            connection.close()
        if response.status == 200 and json.loads(body) == {
            "status": "ok",
            "adapter": "running",
        }:
            return
        raise RuntimeError(f"Unexpected health response: HTTP {response.status}")

    raise RuntimeError(f"Server failed to report health. Exit code: {process.poll()}")


with tempfile.TemporaryDirectory(prefix="ors-container-smoke-") as directory:
    log_path = Path(directory) / "server.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            ["sh", "/app/entrypoint.sh"],
            cwd=directory,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            check_health(process)
            if not re.search(
                r"Server 'sqlite' provides [1-9][0-9]* tools:",
                log_path.read_text(encoding="utf-8"),
            ):
                raise RuntimeError("The bundled SQLite server did not provide tools.")
        except Exception:
            print(log_path.read_text(encoding="utf-8"))
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

print("Container health and bundled SQLite tools verified.")
