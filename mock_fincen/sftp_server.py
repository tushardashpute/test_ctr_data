"""Mock FinCEN SDTM SFTP server (MVP Step 16). Loopback only; nothing leaves this machine.

Layout under the server root:
    /submissions   clients upload CTR batch XML here (use a ``.part`` name, then rename)
    /acks          the server writes, per submission ``<stem>``:
                     <stem>.ack.xml     official-format acknowledgement (accepted batches only)
                     <stem>.ack.json    review detail with per-report synthetic BSA IDs
                     <stem>.status.json synthetic submission status: ACCEPTED, ACCEPTED_WITH_WARNINGS or REJECTED

The official submission-status message schema is not in this repository, so
``status.json`` is a local, clearly synthetic stand-in, not FinCEN's format.
Rejection is decided by validating the upload against the official CTR XSD.
The acknowledgement delay is synthetic, not real FinCEN response time.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

import paramiko

from ctr_fincen_ack import write_acknowledgement
from ctr_fincen_schema import CTR_SCHEMA_NAME, validate_against_schema

DEFAULT_PORT = 2222
LOCAL_USER = "pocuser"


def require_loopback(host: str) -> str:
    resolved = socket.gethostbyname(host)
    if not ipaddress.ip_address(resolved).is_loopback:
        raise ValueError(f"Refusing non-loopback destination {host!r}: this POC never contacts real endpoints")
    return resolved


def host_key_fingerprint(key: paramiko.PKey) -> str:
    return "SHA256:" + hashlib.sha256(key.asbytes()).hexdigest()


def _load_or_create_host_key(path: Path) -> paramiko.RSAKey:
    if path.exists():
        return paramiko.RSAKey.from_private_key_file(str(path))
    key = paramiko.RSAKey.generate(2048)
    path.parent.mkdir(parents=True, exist_ok=True)
    key.write_private_key_file(str(path))
    os.chmod(path, 0o600)
    return key


def process_submission(root: Path, name: str, delay_ms: int = 0) -> dict[str, Any]:
    """Validate an uploaded batch and write the acknowledgement/status files."""
    if delay_ms:
        time.sleep(delay_ms / 1000)
    source = root / "submissions" / name
    acks = root / "acks"
    acks.mkdir(parents=True, exist_ok=True)
    stem = name[: -len(".xml")] if name.endswith(".xml") else name
    data = source.read_bytes()
    status: dict[str, Any] = {
        "synthetic": True,
        "file": name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "note": "Synthetic status message; not FinCEN's official submission-status format.",
    }
    try:
        valid, errors = validate_against_schema(source, CTR_SCHEMA_NAME)
    except Exception as error:  # malformed XML is a rejection, not a server crash
        valid, errors = False, [f"{type(error).__name__}: {error}"]
    if not valid:
        status.update({"status": "REJECTED", "errors": [str(e)[:300] for e in errors][:25], "bsaIds": 0})
    else:
        review = write_acknowledgement(source, acks / f"{stem}.ack.xml", stem)
        status.update(
            {
                "status": "ACCEPTED_WITH_WARNINGS" if review["warningCount"] else "ACCEPTED",
                "errors": [],
                "warningCount": review["warningCount"],
                "bsaIds": len(review["reports"]),
            }
        )
    tmp = acks / f".{stem}.status.tmp"
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, acks / f"{stem}.status.json")  # written last, atomically: clients poll for it
    return status


class _Auth(paramiko.ServerInterface):
    def __init__(self, username: str, password: str) -> None:
        self.username, self.password = username, password

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_auth_password(self, username: str, password: str) -> int:
        ok = username == self.username and password == self.password
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username: str) -> str:
        return "password"


class _Handle(paramiko.SFTPHandle):
    def __init__(self, flags: int, on_close) -> None:
        super().__init__(flags)
        self._on_close = on_close

    def close(self) -> None:
        super().close()
        if self._on_close:
            self._on_close(self.filename)

    def stat(self):
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat((self.readfile or self.writefile).fileno()))
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def chattr(self, attr):
        return paramiko.SFTP_OK


def _make_sftp_interface(root: Path, on_upload):
    class _Sftp(paramiko.SFTPServerInterface):
        def _real(self, path: str) -> Path:
            target = (root / path.lstrip("/")).resolve()
            if root.resolve() not in (target, *target.parents):
                raise PermissionError("path escapes server root")
            return target

        def _guard(self, func, path, *args):
            try:
                return func(self._real(path), *args)
            except PermissionError:
                return paramiko.SFTP_PERMISSION_DENIED
            except OSError as error:
                return paramiko.SFTPServer.convert_errno(error.errno)

        def canonicalize(self, path: str) -> str:
            clean = os.path.normpath("/" + path.lstrip("/"))
            return clean

        def list_folder(self, path: str):
            def run(real: Path):
                out = []
                for item in sorted(real.iterdir()):
                    attr = paramiko.SFTPAttributes.from_stat(item.stat())
                    attr.filename = item.name
                    out.append(attr)
                return out
            return self._guard(run, path)

        def stat(self, path: str):
            return self._guard(lambda p: paramiko.SFTPAttributes.from_stat(p.stat()), path)

        def lstat(self, path: str):
            return self._guard(lambda p: paramiko.SFTPAttributes.from_stat(p.lstat()), path)

        def open(self, path: str, flags: int, attr):
            try:
                real = self._real(path)
            except PermissionError:
                return paramiko.SFTP_PERMISSION_DENIED
            writing = bool(flags & (os.O_WRONLY | os.O_RDWR))
            if writing and real.parent.name != "submissions":
                return paramiko.SFTP_PERMISSION_DENIED  # uploads only into /submissions
            try:
                fd = os.open(real, flags | getattr(os, "O_BINARY", 0), 0o644)
            except OSError as error:
                return paramiko.SFTPServer.convert_errno(error.errno)
            mode = "wb" if flags & os.O_WRONLY else ("r+b" if flags & os.O_RDWR else "rb")
            handle = _Handle(flags, on_upload if writing else None)
            handle.filename = str(real)
            handle.readfile = handle.writefile = os.fdopen(fd, mode)
            return handle

        def remove(self, path: str):
            return paramiko.SFTP_PERMISSION_DENIED  # clients cannot delete server files

        def rename(self, oldpath: str, newpath: str):
            try:
                old, new = self._real(oldpath), self._real(newpath)
                if new.parent.name != "submissions":
                    return paramiko.SFTP_PERMISSION_DENIED
                os.replace(old, new)
            except PermissionError:
                return paramiko.SFTP_PERMISSION_DENIED
            except OSError as error:
                return paramiko.SFTPServer.convert_errno(error.errno)
            on_upload(str(new))
            return paramiko.SFTP_OK

        def mkdir(self, path: str, attr):
            return paramiko.SFTP_PERMISSION_DENIED

    return _Sftp


class MockFinCenSftpServer:
    def __init__(
        self,
        root: Path,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        username: str = LOCAL_USER,
        password: str = "poc-local-only",
        ack_delay_ms: int = 500,
    ) -> None:
        self.host = require_loopback(host)
        self.root = Path(root)
        self.requested_port = port
        self.username, self.password = username, password
        self.ack_delay_ms = ack_delay_ms
        for sub in ("submissions", "acks"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.host_key = _load_or_create_host_key(self.root / "host_key")
        self.fingerprint = host_key_fingerprint(self.host_key)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.port = port
        self._processed: set[str] = set()
        self._lock = threading.Lock()

    def _on_upload(self, path: str) -> None:
        name = Path(path).name
        if name.endswith(".part") or not name.endswith(".xml"):
            return
        with self._lock:
            key = f"{name}:{Path(path).stat().st_size}"
            if key in self._processed:
                return
            self._processed.add(key)
        worker = threading.Thread(target=process_submission, args=(self.root, name, self.ack_delay_ms), daemon=True)
        worker.start()
        self._threads.append(worker)

    def client_config(self) -> dict[str, Any]:
        return {
            "host": self.host, "port": self.port, "username": self.username,
            "password": self.password, "hostKeyFingerprint": self.fingerprint,
        }

    def start(self) -> "MockFinCenSftpServer":
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.requested_port))
        self._sock.listen(8)
        self._sock.settimeout(0.3)
        self.port = self._sock.getsockname()[1]
        (self.root / "client.json").write_text(json.dumps(self.client_config(), indent=2), encoding="utf-8")
        os.chmod(self.root / "client.json", 0o600)
        thread = threading.Thread(target=self._accept_loop, daemon=True)
        thread.start()
        self._threads.append(thread)
        return self

    def _accept_loop(self) -> None:
        interface = _make_sftp_interface(self.root, self._on_upload)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except (socket.timeout, OSError):
                continue
            transport = paramiko.Transport(conn)
            transport.add_server_key(self.host_key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, sftp_si=interface)
            try:
                transport.start_server(server=_Auth(self.username, self.password))
            except (paramiko.SSHException, EOFError):
                transport.close()

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            self._sock.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local mock FinCEN SFTP server")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--ack-delay-ms", type=int, default=500)
    args = parser.parse_args()
    server = MockFinCenSftpServer(args.root, port=args.port, ack_delay_ms=args.ack_delay_ms).start()
    print(f"Mock FinCEN SFTP listening on {server.host}:{server.port}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    main()
