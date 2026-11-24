"""Delete old training dataset/runs only. Never touch live TFLite models."""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(r'c:\Egg System')
LIVE = ROOT / 'models' / 'egg_quality_detection.tflite'
LOG = ROOT / 'backend' / '_purge_out.txt'

TARGETS = [
    ROOT / 'runs' / 'egg_quality',
    ROOT / 'datasets' / 'egg_combined' / 'labels' / 'train',
    ROOT / 'datasets' / 'egg_combined' / 'labels' / 'val',
    ROOT / 'datasets' / 'egg_combined' / 'images' / 'train',
    ROOT / 'datasets' / 'egg_combined' / 'images' / 'val',
    ROOT / 'datasets' / 'egg_combined' / 'labels',
    ROOT / 'datasets' / 'egg_combined' / 'images',
    ROOT / 'datasets' / 'egg_combined',
]


def log(msg: str) -> None:
    line = f'{msg}\n'
    print(line, end='', flush=True)
    with LOG.open('a', encoding='utf-8') as fh:
        fh.write(line)


def wipe(path: Path) -> None:
    if not path.exists():
        log(f'already gone {path}')
        return
    log(f'removing {path}')
    if path.is_file():
        path.unlink(missing_ok=True)
        return
    # Delete children first so a single locked file can't block the whole tree silently.
    for root, dirs, files in os.walk(path, topdown=False):
        root_p = Path(root)
        for name in files:
            fp = root_p / name
            try:
                fp.unlink(missing_ok=True)
            except Exception as exc:  # noqa: BLE001
                log(f'  file skip {fp.name}: {exc}')
        for name in dirs:
            dp = root_p / name
            try:
                dp.rmdir()
            except Exception as exc:  # noqa: BLE001
                log(f'  dir skip {dp}: {exc}')
    try:
        path.rmdir()
    except Exception as exc:  # noqa: BLE001
        # Final forced attempt.
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass
        log(f'  final {path}: exists={path.exists()} ({exc})')
    log(f'gone={not path.exists()} {path}')


def main() -> int:
    LOG.write_text('', encoding='utf-8')
    if not LIVE.is_file():
        log('ABORT: live model missing')
        return 2
    before = hashlib.sha256(LIVE.read_bytes()).hexdigest()
    log(f'live_sha_before {before}')

    for target in TARGETS:
        wipe(target)
        time.sleep(0.01)

    for parent in (ROOT / 'datasets', ROOT / 'runs'):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            log(f'removed empty {parent}')

    after = hashlib.sha256(LIVE.read_bytes()).hexdigest()
    log(f'live_sha_after {after}')
    log(f'live_unchanged {before == after}')
    log(f'datasets_exists {(ROOT / "datasets").exists()}')
    log(f'runs_exists {(ROOT / "runs").exists()}')
    log('models:')
    for child in sorted((ROOT / 'models').iterdir(), key=lambda p: p.name.lower()):
        kind = 'DIR' if child.is_dir() else child.stat().st_size
        log(f'  {child.name} {kind}')
    ok = before == after and LIVE.is_file()
    log(f'OK={ok}')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
