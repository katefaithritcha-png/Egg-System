"""Merge Clean + Crack + Dirty into one YOLO detect dataset.

Classes:
  0 = clean
  1 = crack
  2 = dirty

Clean/Dirty source folders have no boxes → full-frame box.
Crack YOLO labels (brown/white) → both remapped to class 1.
"""
from __future__ import annotations

import random
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'datasets' / 'egg_combined'
CLEAN_DIR = Path(r'C:\Users\ADMIN\Downloads\clean_egg_all_1500_one_folder')
CRACK_DIR = Path(r'C:\Users\ADMIN\Downloads\Egg Crack Detection.v1i.yolov8 (1)')
DIRTY_DIR = Path(r'C:\Users\ADMIN\Downloads\DIrty Egg.v1i.folder')

# Balance so Clean does not drown Crack/Dirty on CPU training.
PER_CLASS = 1400
VAL_FRAC = 0.15
SEED = 42
FULL_BOX = '0.5 0.5 0.92 0.92'  # inset full-frame box


def _clear_out() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for split in ('train', 'val'):
        (OUT / 'images' / split).mkdir(parents=True, exist_ok=True)
        (OUT / 'labels' / split).mkdir(parents=True, exist_ok=True)


def _pick(files: list[Path], n: int) -> list[Path]:
    files = sorted(files)
    random.Random(SEED).shuffle(files)
    return files[: min(n, len(files))]


def _split(files: list[Path]) -> tuple[list[Path], list[Path]]:
    random.Random(SEED).shuffle(files)
    n_val = max(1, int(len(files) * VAL_FRAC))
    return files[n_val:], files[:n_val]


def _copy_pair(img: Path, label_text: str, split: str, tag: str, idx: int) -> None:
    stem = f'{tag}_{idx:05d}'
    ext = img.suffix.lower() or '.jpg'
    dst_img = OUT / 'images' / split / f'{stem}{ext}'
    dst_lab = OUT / 'labels' / split / f'{stem}.txt'
    shutil.copy2(img, dst_img)
    dst_lab.write_text(label_text.strip() + '\n', encoding='utf-8')


def add_clean() -> None:
    imgs = _pick(list(CLEAN_DIR.glob('*.jpg')), PER_CLASS)
    train, val = _split(imgs)
    for i, img in enumerate(train):
        _copy_pair(img, f'0 {FULL_BOX}', 'train', 'clean', i)
    for i, img in enumerate(val):
        _copy_pair(img, f'0 {FULL_BOX}', 'val', 'clean', i)
    print(f'[clean] train={len(train)} val={len(val)}')


def add_dirty() -> None:
    imgs = _pick(list(DIRTY_DIR.rglob('*.jpg')), PER_CLASS)
    train, val = _split(imgs)
    for i, img in enumerate(train):
        _copy_pair(img, f'2 {FULL_BOX}', 'train', 'dirty', i)
    for i, img in enumerate(val):
        _copy_pair(img, f'2 {FULL_BOX}', 'val', 'dirty', i)
    print(f'[dirty] train={len(train)} val={len(val)}')


def add_crack() -> None:
    img_dir = CRACK_DIR / 'train' / 'images'
    lab_dir = CRACK_DIR / 'train' / 'labels'
    pairs: list[tuple[Path, Path]] = []
    for img in img_dir.glob('*.jpg'):
        lab = lab_dir / f'{img.stem}.txt'
        if lab.is_file():
            pairs.append((img, lab))
    random.Random(SEED).shuffle(pairs)
    pairs = pairs[: min(PER_CLASS, len(pairs))]
    files = [p[0] for p in pairs]
    lab_map = {p[0]: p[1] for p in pairs}
    train, val = _split(files)

    def remap(lab: Path) -> str:
        lines_out = []
        for line in lab.read_text(encoding='utf-8', errors='ignore').splitlines():
            parts = line.strip().split()
            if len(parts) < 5:
                continue
            # brown/white crack → class 1
            parts[0] = '1'
            lines_out.append(' '.join(parts))
        if not lines_out:
            lines_out.append(f'1 {FULL_BOX}')
        return '\n'.join(lines_out)

    for i, img in enumerate(train):
        _copy_pair(img, remap(lab_map[img]), 'train', 'crack', i)
    for i, img in enumerate(val):
        _copy_pair(img, remap(lab_map[img]), 'val', 'crack', i)
    print(f'[crack] train={len(train)} val={len(val)}')


def write_yaml() -> Path:
    yaml_path = OUT / 'data.yaml'
    yaml_path.write_text(
        '\n'.join([
            f'path: {OUT.as_posix()}',
            'train: images/train',
            'val: images/val',
            'nc: 3',
            "names: ['clean', 'crack', 'dirty']",
            '',
        ]),
        encoding='utf-8',
    )
    return yaml_path


def main() -> None:
    assert CLEAN_DIR.is_dir(), CLEAN_DIR
    assert CRACK_DIR.is_dir(), CRACK_DIR
    assert DIRTY_DIR.is_dir(), DIRTY_DIR
    _clear_out()
    add_clean()
    add_crack()
    add_dirty()
    yaml_path = write_yaml()
    n_train = len(list((OUT / 'images' / 'train').glob('*')))
    n_val = len(list((OUT / 'images' / 'val').glob('*')))
    print(f'[ok] dataset {OUT} train={n_train} val={n_val}')
    print(f'[ok] yaml {yaml_path}')


if __name__ == '__main__':
    main()
