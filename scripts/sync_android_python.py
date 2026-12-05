"""Sync El Grande desktop Python packages + Tomey launcher icons into android/."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_DST = ROOT / "android" / "app" / "src" / "main" / "python"
RES_DIR = ROOT / "android" / "app" / "src" / "main" / "res"

SKIP_DIRS = {"__pycache__", "tests", ".pytest_cache", "data_runtime", "logs", "profile", "exports"}
SKIP_PREFIXES = ("test_",)
SKIP_SUFFIXES = (".pyc", ".pyo", ".sqlite3", ".db", ".log")


def _copy_tree(src: Path, dst: Path) -> int:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if item.is_dir():
            continue
        if item.name.startswith(SKIP_PREFIXES) or item.suffix.lower() in SKIP_SUFFIXES:
            continue
        if item.name in (".env", "desk.env"):
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        count += 1
    return count


def _generate_launcher_icons() -> None:
    """Create crisp Tomey General Company launcher icons for all Android densities."""
    logo_src = ROOT / "integrations" / "all_by_devoll" / "brand" / "tomey.png"
    if not logo_src.is_file():
        raise FileNotFoundError(f"Missing Tomey badge PNG: {logo_src}")
    # Also copy into res/drawable/tomey_badge.png for the native splash screen
    drawable_dir = RES_DIR / "drawable"
    drawable_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(logo_src, drawable_dir / "tomey_badge.png")

    densities = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }
    try:
        from PIL import Image, ImageDraw
        src_img = Image.open(logo_src).convert("RGBA")
        for folder, size in densities.items():
            out_dir = RES_DIR / folder
            out_dir.mkdir(parents=True, exist_ok=True)
            # Red Tomey badge (#c9031e) with teal (#00c4bf) border matching El Grande sidebar
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            radius = max(4, size // 6)
            border = max(2, size // 24)
            draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=(0, 196, 191, 255))
            draw.rounded_rectangle(
                [border, border, size - 1 - border, size - 1 - border],
                radius=max(2, radius - border),
                fill=(201, 3, 30, 255),
            )
            pad = max(4, size // 10)
            inner = size - 2 * pad
            resized = src_img.resize((inner, inner), Image.LANCZOS)
            canvas.paste(resized, (pad, pad), resized)
            canvas.save(out_dir / "ic_launcher.png", "PNG")
            canvas.save(out_dir / "ic_launcher_round.png", "PNG")
        print("Generated PIL Tomey General Company launcher icons for all densities.")
    except ImportError:
        for folder in densities:
            out_dir = RES_DIR / folder
            out_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(logo_src, out_dir / "ic_launcher.png")
            shutil.copy2(logo_src, out_dir / "ic_launcher_round.png")
        print("Copied Tomey General Company PNG icons (Pillow not installed locally).")


def main() -> None:
    n_desk = _copy_tree(ROOT / "integrations" / "all_by_devoll", PY_DST / "desk_pkg")
    n_outreach = _copy_tree(ROOT / "outreach", PY_DST / "outreach_pkg")
    # Ensure Manistee seed CSV is copied into outreach_pkg/data/
    seed_src = ROOT / "outreach" / "data" / "manistee-county-prospects.csv"
    if seed_src.is_file():
        dst_csv = PY_DST / "outreach_pkg" / "data" / "manistee-county-prospects.csv"
        dst_csv.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(seed_src, dst_csv)
    _generate_launcher_icons()
    print(f"Synced {n_desk} desk files and {n_outreach} outreach files into {PY_DST}")


if __name__ == "__main__":
    main()
