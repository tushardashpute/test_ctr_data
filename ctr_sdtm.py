"""Real FinCEN filing over SDTM (Secure Direct Transfer Mode), DISABLED by default.

Nothing in the POC calls this unless every gate below is satisfied. It exists so the real path is written,
reviewable and testable without ever being switched on by accident.

Gates (all required):
  1. ``CTR_SDTM_ENABLED=true``                      master switch; anything else raises ``SdtmDisabled``.
  2. Connection settings from the environment       host, port, username, auth, pinned host-key fingerprint.
  3. A pinned host-key fingerprint                  host-key verification cannot be turned off.
  4. ``confirm_real_filing=True`` on each call      a deliberate per-submission acknowledgement.
  5. The XML must already be XSD-validated          checked by the caller (the A2A submission agent).

Credentials come only from environment variables (or a key file path) and are never written to the repo,
logs, ledger or ``repr``. The upload/ack directory names are configuration, because they are assigned by
FinCEN when an SDTM account is provisioned; confirm them, the acknowledgement file naming, and whether the
service tolerates the ``.part`` rename, against FinCEN's SDTM documentation before enabling.

Environment variables:
  CTR_SDTM_ENABLED, CTR_SDTM_HOST, CTR_SDTM_PORT, CTR_SDTM_USERNAME,
  CTR_SDTM_PASSWORD or CTR_SDTM_KEY_PATH (+ CTR_SDTM_KEY_PASSPHRASE),
  CTR_SDTM_HOST_KEY_FINGERPRINT (format SHA256:<hex>, as produced by ``host_key_fingerprint``),
  CTR_SDTM_SUBMIT_DIR, CTR_SDTM_ACK_DIR
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from ctr_sftp import SftpSubmitter
from ctr_logging import get_logger, log_event


class SdtmDisabled(RuntimeError):
    """Raised when real filing is not switched on. This is the normal state."""


class SdtmConfigError(RuntimeError):
    """Raised when real filing is switched on but the configuration is incomplete or unsafe."""


REQUIRED = ("CTR_SDTM_HOST", "CTR_SDTM_PORT", "CTR_SDTM_USERNAME", "CTR_SDTM_HOST_KEY_FINGERPRINT",
            "CTR_SDTM_SUBMIT_DIR", "CTR_SDTM_ACK_DIR")


def is_enabled(env: Mapping[str, str] | None = None) -> bool:
    return (env if env is not None else os.environ).get("CTR_SDTM_ENABLED", "").strip().lower() == "true"


def load_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = env if env is not None else os.environ
    if not is_enabled(env):
        raise SdtmDisabled("Real FinCEN filing is disabled (set CTR_SDTM_ENABLED=true to enable).")
    missing = [name for name in REQUIRED if not env.get(name, "").strip()]
    if not (env.get("CTR_SDTM_PASSWORD") or env.get("CTR_SDTM_KEY_PATH")):
        missing.append("CTR_SDTM_PASSWORD or CTR_SDTM_KEY_PATH")
    if missing:
        raise SdtmConfigError("Missing SDTM settings: " + ", ".join(missing))
    fingerprint = env["CTR_SDTM_HOST_KEY_FINGERPRINT"].strip()
    if not fingerprint.startswith("SHA256:"):
        raise SdtmConfigError("CTR_SDTM_HOST_KEY_FINGERPRINT must look like SHA256:<hex>")
    config: dict[str, Any] = {
        "host": env["CTR_SDTM_HOST"].strip(),
        "port": int(env["CTR_SDTM_PORT"]),
        "username": env["CTR_SDTM_USERNAME"],
        "hostKeyFingerprint": fingerprint,
        "submitDir": env["CTR_SDTM_SUBMIT_DIR"].strip(),
        "ackDir": env["CTR_SDTM_ACK_DIR"].strip(),
    }
    if env.get("CTR_SDTM_KEY_PATH"):
        config["keyPath"] = env["CTR_SDTM_KEY_PATH"]
        if env.get("CTR_SDTM_KEY_PASSPHRASE"):
            config["keyPassphrase"] = env["CTR_SDTM_KEY_PASSPHRASE"]
    else:
        config["password"] = env["CTR_SDTM_PASSWORD"]
    return config


class SdtmSubmitter:
    def __init__(self, config: dict[str, Any]) -> None:
        self._config = config
        self._client = SftpSubmitter(config, loopback_only=False)

    def __repr__(self) -> str:  # never expose credentials
        return f"SdtmSubmitter(host={self._config['host']!r}, port={self._config['port']})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "SdtmSubmitter":
        return cls(load_config(env))

    def submit(self, xml_path: str | Path, *, confirm_real_filing: bool = False) -> dict[str, Any]:
        """Upload one validated CTRX batch to FinCEN. Returns delivery details; acceptance arrives later."""
        if not confirm_real_filing:
            raise SdtmDisabled("Real filing needs confirm_real_filing=True on each call.")
        path = Path(xml_path)
        if path.suffix.lower() != ".xml" or not path.is_file():
            raise SdtmConfigError("Only an existing .xml batch file can be submitted.")
        result = self._client.upload(path)
        log_event(get_logger("sdtm"), "sdtm_upload", file=path.name, attempts=result["attempts"],
                  already_present=result["alreadyPresent"])
        return result

    def fetch_acknowledgements(self, xml_name: str, destination: Path) -> list[Path]:
        """Download any acknowledgement files whose name contains the batch file stem. No parsing is assumed."""
        stem = Path(xml_name).stem
        destination.mkdir(parents=True, exist_ok=True)
        downloaded: list[Path] = []
        client = self._client._connect()
        try:
            for name in client.listdir(self._client.ack_dir):
                if stem in name:
                    target = destination / name
                    client.get(f"{self._client.ack_dir}/{name}", str(target))
                    downloaded.append(target)
        finally:
            self._client._close(client)
        return downloaded


if __name__ == "__main__":
    print("SDTM filing:", "ENABLED" if is_enabled() else "disabled (default)")
