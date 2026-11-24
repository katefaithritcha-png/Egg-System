"""Permanently delete old training datasets/runs. Does NOT touch live models."""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(r"c:\Egg System")
LOG = ROOT / "_wipe_log.txt"
LIVE_TFLITE = ROOT / "models" / "egg_quality_detection.tflite"
DONE_FLAG = ROOT / "_wipe_done.flag"

# Never touch anything under models/
FORBIDDEN_PREFIXES = (
    str(ROOT / "models").lower(),
)


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def is_forbidden(path: Path) -> bool:
    low = str(path).lower()
    return any(low == p or low.startswith(p + os.sep) for p in FORBIDDEN_PREFIXES)


def wipe_tree(path: Path) -> tuple[int, int]:
    if not path.exists():
        log(f"SKIP missing: {path}")
        return 0, 0
    if is_forbidden(path):
        log(f"REFUSING forbidden path: {path}")
        return 0, 0
    log(f"WIPING {path}")
    files = 0
    errors = 0
    try:
        for dirpath, dirnames, filenames in os.walk(path, topdown=False):
            # Safety: never descend into models
            dirnames[:] = [d for d in dirnames if not is_forbidden(Path(dirpath) / d)]
            for name in filenames:
                fp = Path(dirpath) / name
                if is_forbidden(fp):
                    continue
                try:
                    try:
                        fp.chmod(0o666)
                    except OSError:
                        pass
                    fp.unlink()
                    files += 1
                    if files % 200 == 0:
                        log(f"  deleted {files} files...")
                except OSError as e:
                    errors += 1
                    if errors <= 30:
                        log(f"  FAIL file {fp.name}: {e}")
            for name in dirnames:
                dp = Path(dirpath) / name
                if is_forbidden(dp):
                    continue
                try:
                    os.rmdir(dp)
                except OSError:
                    shutil.rmtree(dp, ignore_errors=True)
        shutil.rmtree(path, ignore_errors=True)
    except Exception as e:
        log(f"WALK ERROR: {e}")
    log(f"DONE {path} deleted_files={files} errors={errors} still_exists={path.exists()}")
    return files, errors


def remove_if_empty(path: Path) -> None:
    try:
        if path.exists() and not any(path.iterdir()):
            path.rmdir()
            log(f"removed empty {path}")
        else:
            log(f"parent {path} exists={path.exists()}")
    except OSError as e:
        log(f"parent cleanup {path}: {e}")


def collect_targets() -> list[Path]:
    targets: list[Path] = []
    for parent_name, leaf in (("runs", "egg_quality"), ("datasets", "egg_combined")):
        parent = ROOT / parent_name
        if not parent.exists():
            continue
        for child in parent.iterdir():
            if not child.is_dir():
                continue
            if child.name == leaf or child.name.startswith("_DELETE_"):
                targets.append(child)
    return targets


def main() -> int:
    if DONE_FLAG.exists():
        DONE_FLAG.unlink()
    LOG.write_text("", encoding="utf-8")
    log("=== purge start ===")
    log(f"pid={os.getpid()}")

    if not LIVE_TFLITE.exists():
        log(f"ABORT live model missing: {LIVE_TFLITE}")
        return 2
    before = sha256(LIVE_TFLITE)
    log(f"LIVE SHA256 before={before}")

    targets = collect_targets()
    log(f"targets={[str(t) for t in targets]}")

    total_files = 0
    total_errors = 0
    for t in targets:
        # Try rename to drop casual locks
        if t.name in ("egg_quality", "egg_combined"):
            dest = t.with_name(f"_DELETE_{uuid.uuid4().hex[:8]}")
            try:
                t.rename(dest)
                log(f"renamed {t.name} -> {dest.name}")
                t = dest
            except OSError as e:
                log(f"rename failed ({e}); wiping in place")
        f, e = wipe_tree(t)
        total_files += f
        total_errors += e

    remove_if_empty(ROOT / "runs")
    remove_if_empty(ROOT / "datasets")

    if not LIVE_TFLITE.exists():
        log("ABORT live model missing after purge")
        return 3
    after = sha256(LIVE_TFLITE)
    log(f"LIVE SHA256 after ={after}")
    log(f"LIVE unchanged={before == after}")
    log(f"savedmodel={(ROOT / 'models' / 'savedmodel').exists()}")
    log(f"egg_combined={(ROOT / 'datasets' / 'egg_combined').exists()}")
    log(f"runs_quality={(ROOT / 'runs' / 'egg_quality').exists()}")
    log(f"totals files={total_files} errors={total_errors}")
    log("models contents:")
    for p in sorted((ROOT / "models").iterdir()):
        log(f"  {p.name}")
    log("=== purge end ===")
    DONE_FLAG.write_text("ok\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
