"""Tee backend/relay console output into rotating log files.

The farm launchers keep visible cmd windows, so stdout/stderr must stay on the
console. This module wraps both streams and mirrors them to ``backend/logs``
without changing what the operator sees. Safe to import more than once.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

_MAX_BYTES = 5 * 1024 * 1024
_ROOT = Path(__file__).resolve().parent
_LOG_DIR = _ROOT / 'logs'
_SINKS = {}  # type: ignore[var-annotated]  # path -> _Sink
_SINK_LOCK = threading.Lock()


class _Sink:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.handle = path.open('a', encoding='utf-8', errors='replace', buffering=1)

    def write(self, data: str) -> None:
        if not data:
            return
        try:
            size = len(data.encode('utf-8', errors='replace'))
        except Exception:
            size = len(data)
        with self.lock:
            try:
                if self.handle.tell() + size > _MAX_BYTES:
                    self.handle.flush()
                    self.handle.close()
                    backup = self.path.with_name(self.path.name + '.1')
                    try:
                        if backup.exists():
                            backup.unlink()
                        self.path.rename(backup)
                    except OSError:
                        pass
                    self.handle = self.path.open(
                        'a', encoding='utf-8', errors='replace', buffering=1,
                    )
                self.handle.write(data)
                self.handle.flush()
            except Exception:
                # Logging must never take down the farm process.
                pass

    def flush(self) -> None:
        with self.lock:
            try:
                self.handle.flush()
            except Exception:
                pass


class _Tee:
    def __init__(self, stream: Any, sink: _Sink) -> None:
        self._stream = stream
        self._sink = sink

    def write(self, data: str) -> None:
        try:
            self._stream.write(data)
        except Exception:
            pass
        self._sink.write(data)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except Exception:
            pass
        self._sink.flush()

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def isatty(self) -> bool:
        return bool(getattr(self._stream, 'isatty', lambda: False)())

    def fileno(self) -> int:
        try:
            return int(self._stream.fileno())
        except Exception:
            return -1

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def enable_file_log(name: str) -> Path | None:
    """Mirror stdout/stderr to ``backend/logs/<name>.log`` (5 MB rotation)."""
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None

    path = _LOG_DIR / f'{name}.log'
    with _SINK_LOCK:
        sink = _SINKS.get(str(path))
        if sink is None:
            try:
                sink = _Sink(path)
            except OSError:
                return None
            _SINKS[str(path)] = sink

        if not isinstance(sys.stdout, _Tee):
            sys.stdout = _Tee(sys.stdout, sink)
        if not isinstance(sys.stderr, _Tee):
            sys.stderr = _Tee(sys.stderr, sink)
    return path
