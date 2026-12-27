"""SFTP client for the mock FinCEN endpoint (MVP Steps 17-18).

Host-key verification is mandatory: the server's key fingerprint must equal the
pinned value from the server's client config. Non-loopback destinations are
refused. An upload whose outcome is uncertain is reconciled against the remote
file before any resubmission.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import paramiko

from mock_fincen.sftp_server import host_key_fingerprint, require_loopback


class HostKeyMismatch(RuntimeError):
    pass


class SftpSubmitter:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.host = require_loopback(config["host"])
        self.port = int(config["port"])

    @classmethod
    def from_file(cls, path: str | Path) -> "SftpSubmitter":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def _connect(self) -> paramiko.SFTPClient:
        transport = paramiko.Transport((self.host, self.port))
        try:
            transport.start_client(timeout=10)
            actual = host_key_fingerprint(transport.get_remote_server_key())
            if actual != self.config["hostKeyFingerprint"]:
                raise HostKeyMismatch("Server host key does not match the pinned fingerprint; refusing to authenticate")
            transport.auth_password(self.config["username"], self.config["password"])
            return paramiko.SFTPClient.from_transport(transport)
        except BaseException:
            transport.close()
            raise

    @staticmethod
    def _sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def _remote_matches(self, client: paramiko.SFTPClient, remote: str, local_bytes: bytes) -> bool:
        try:
            if client.stat(remote).st_size != len(local_bytes):
                return False
            with client.open(remote, "rb") as handle:
                return self._sha256(handle.read()) == self._sha256(local_bytes)
        except (OSError, IOError):
            return False

    @staticmethod
    def _close(client: paramiko.SFTPClient) -> None:
        transport = client.get_channel().get_transport()
        client.close()
        transport.close()

    def upload(self, local_path: str | Path, retries: int = 3, backoff_seconds: float = 0.5) -> dict[str, Any]:
        """Upload ``local_path`` into /submissions exactly once. Returns timing and attempt details."""
        local = Path(local_path)
        data = local.read_bytes()
        remote = f"/submissions/{local.name}"
        started = time.perf_counter_ns()
        last_error: BaseException | None = None
        for attempt in range(retries + 1):
            try:
                client = self._connect()
                try:
                    elapsed = lambda: round((time.perf_counter_ns() - started) / 1e6, 3)  # noqa: E731
                    if self._remote_matches(client, remote, data):
                        # An earlier attempt (or its lost response) already delivered this exact file.
                        return {"remotePath": remote, "attempts": attempt + 1, "alreadyPresent": True, "uploadMs": elapsed()}
                    part = remote + ".part"
                    with client.open(part, "wb") as handle:
                        handle.write(data)
                    client.rename(part, remote)
                    return {"remotePath": remote, "attempts": attempt + 1, "alreadyPresent": False, "uploadMs": elapsed()}
                finally:
                    self._close(client)
            except HostKeyMismatch:
                raise
            except (OSError, EOFError, paramiko.SSHException) as error:
                last_error = error
                if attempt < retries:
                    time.sleep(backoff_seconds * (2 ** attempt))
        raise RuntimeError(f"SFTP upload failed after {retries + 1} attempts: {type(last_error).__name__}")

    def fetch_status(
        self, local_name: str, destination: Path, timeout_seconds: float = 30.0, interval_seconds: float = 0.2
    ) -> dict[str, Any]:
        """Poll /acks for the status of one submission; download its files into ``destination``."""
        stem = local_name[:-4] if local_name.endswith(".xml") else local_name
        destination.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter_ns()
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            client = self._connect()
            try:
                names = client.listdir("/acks")
                if f"{stem}.status.json" in names:
                    files = {}
                    for suffix in ("status.json", "ack.xml", "ack.json"):
                        name = f"{stem}.{suffix}"
                        if name in names:
                            client.get(f"/acks/{name}", str(destination / name))
                            files[suffix] = destination / name
                    status = json.loads(files["status.json"].read_text(encoding="utf-8"))
                    return {
                        "status": status,
                        "files": {k: str(v) for k, v in files.items()},
                        "ackWaitMs": round((time.perf_counter_ns() - started) / 1e6, 3),
                    }
            finally:
                self._close(client)
            time.sleep(interval_seconds)
        raise TimeoutError(f"No acknowledgement status for {local_name} within {timeout_seconds}s")
