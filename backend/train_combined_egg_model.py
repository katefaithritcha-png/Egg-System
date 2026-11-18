"""Train one YOLO for Clean / Crack / Dirty and save to models/egg_quality.pt."""
from __future__ import annotations

import shutil
from pathlib import Path

from ultralytics import YOLO

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'datasets' / 'egg_combined' / 'data.yaml'
OUT_PT = ROOT / 'models' / 'egg_quality.pt'
RUN_DIR = ROOT / 'runs' / 'egg_quality'


def main() -> None:
    if not DATA.is_file():
        raise SystemExit(f'Missing dataset yaml: {DATA} — run build_combined_egg_dataset.py first')
    OUT_PT.parent.mkdir(parents=True, exist_ok=True)
    if RUN_DIR.exists():
        shutil.rmtree(RUN_DIR)

    # Nano + 320 keeps CPU training practical; still good enough for live quality.
    model = YOLO('yolov8n.pt')
    results = model.train(
        data=str(DATA),
        epochs=12,
        imgsz=320,
        batch=8,
        device='cpu',
        project=str(ROOT / 'runs'),
        name='egg_quality',
        exist_ok=True,
        patience=5,
        workers=2,
        verbose=True,
    )
    best = Path(results.save_dir) / 'weights' / 'best.pt'
    if not best.is_file():
        raise SystemExit(f'Train finished but best.pt missing: {best}')
    shutil.copy2(best, OUT_PT)
    print(f'[ok] combined model -> {OUT_PT}')
    # Quick sanity
    m = YOLO(str(OUT_PT))
    print('[ok] classes', m.names)


if __name__ == '__main__':
    main()
