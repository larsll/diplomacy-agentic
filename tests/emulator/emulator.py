"""Start and stop one AWS Emulator process and point the AWS SDK at it.

Each emulator keeps all state in memory, listens on a port the OS assigns (``-p 0``) and writes
its per-run credentials, SDK config and CA certificate under ``~/.aws/emulator/<port>/``. Its
startup log lines (a stable interface within a major version) say where those are.
"""

from __future__ import annotations

import collections
import contextlib
import json
import os
import queue
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Self

_STARTUP_TIMEOUT_SECONDS = 30
# Stops a leaked emulator (e.g. after a killed test run) by itself.
_IDLE_TIMEOUT_SECONDS = 900


@dataclass(frozen=True)
class EmulatorEndpoint:
    """Where one running emulator serves, and the files its SDK clients need."""

    endpoint_url: str
    config_file: str
    credentials_file: str
    ca_file: str

    def sdk_environment(self, region: str) -> dict[str, str]:
        """Environment variables that route the AWS CLI and boto3 to this emulator only."""
        return {
            "AWS_ENDPOINT_URL": self.endpoint_url,
            "AWS_CONFIG_FILE": self.config_file,
            "AWS_SHARED_CREDENTIALS_FILE": self.credentials_file,
            "AWS_CA_BUNDLE": self.ca_file,
            "AWS_EC2_METADATA_DISABLED": "true",
            # Otherwise botocore sends e.g. StartSyncExecution to `sync-127.0.0.1`.
            "AWS_DISABLE_HOST_PREFIX_INJECTION": "true",
            "AWS_REGION": region,
            "AWS_DEFAULT_REGION": region,
        }


def find_emulator_binary() -> Path | None:
    """``$AWS_EMULATOR_BIN`` if set, else an ``aws-emulator`` on ``PATH``."""
    configured = os.environ.get("AWS_EMULATOR_BIN")
    if configured:
        path = Path(configured)
        return path if path.is_file() and os.access(path, os.X_OK) else None
    found = shutil.which("aws-emulator")
    return Path(found) if found else None


class EmulatorProcess:
    """One emulator process, started on enter and stopped on exit."""

    def __init__(self, binary: Path) -> None:
        self._binary = binary
        self._process: subprocess.Popen[str] | None = None
        self._log: collections.deque[str] = collections.deque(maxlen=200)
        self._lines: queue.Queue[str | None] = queue.Queue()
        self.endpoint: EmulatorEndpoint | None = None

    def __enter__(self) -> Self:
        environment = {**os.environ, "EMULATOR_TELEMETRY": "off"}
        self._process = subprocess.Popen(
            [str(self._binary), "-p", "0", "--idle-timeout", str(_IDLE_TIMEOUT_SECONDS)],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert self._process.stdout is not None
        threading.Thread(target=self._drain, args=(self._process.stdout,), daemon=True).start()
        try:
            self.endpoint = self._await_startup()
        except BaseException:
            self._stop()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop()

    def recent_log(self) -> str:
        """The emulator's last log lines, for diagnosing a failed test."""
        return "\n".join(self._log)

    def _await_startup(self) -> EmulatorEndpoint:
        fields: dict[str, str] = {}
        deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                break
            fields.update(_startup_fields(line))
            if "endpoint_url" in fields and "credentials_file" in fields:
                return EmulatorEndpoint(
                    endpoint_url=fields["endpoint_url"],
                    config_file=fields["config_file"],
                    credentials_file=fields["credentials_file"],
                    ca_file=fields["ca_file"],
                )
        raise RuntimeError(f"AWS Emulator did not start:\n{self.recent_log()}")

    def _drain(self, stdout: IO[str]) -> None:
        for line in stdout:
            self._log.append(line.rstrip())
            self._lines.put(line)
        self._lines.put(None)

    def _stop(self) -> None:
        if self._process is None or self._process.poll() is not None:
            return
        self._process.terminate()
        try:
            self._process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        # A clean stop deletes the run's credentials and certificate but leaves their (now empty)
        # per-port directory behind; drop it so repeated runs don't accumulate them.
        if self.endpoint is not None:
            with contextlib.suppress(OSError):
                Path(self.endpoint.config_file).parent.rmdir()


def _startup_fields(line: str) -> dict[str, str]:
    try:
        record = json.loads(line)
    except json.JSONDecodeError:
        return {}
    fields = record.get("fields") if isinstance(record, dict) else None
    if not isinstance(fields, dict):
        return {}
    wanted = ("endpoint_url", "config_file", "credentials_file", "ca_file")
    return {key: str(fields[key]) for key in wanted if key in fields}
