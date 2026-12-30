"""Used by package.sh: zips the source and the built UI, leaving out secrets and local files."""

import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICTURES = {".jpg", ".jpeg", ".png", ".heic"}  # photos and screenshots can show office details
SKIP = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", "release", "dist"}
version = (ROOT / "VERSION").read_text().strip()
target = ROOT / "release" / f"data-product-studio-{version}.zip"

files = {
    p.relative_to(ROOT): p
    for p in sorted(ROOT.rglob("*"))
    if p.is_file()
    and p.suffix.lower() not in PICTURES
    and not SKIP & set(p.relative_to(ROOT).parts)
    and (p.name == ".env.example" or p.name[:4] != ".env")
}
dist = ROOT / "release" / "dist"
files |= {Path("hub-ui/dist") / p.relative_to(dist): p for p in sorted(dist.rglob("*")) if p.is_file()}
if Path("hub-ui/dist/index.html") not in files:
    sys.exit("The built UI is missing.")
if any(p.suffix in {".pem", ".key", ".keytab"} for p in files):
    sys.exit("A key file would be packaged. Remove it first.")
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
    for name, path in files.items():
        z.write(path, Path("data-product-studio") / name)
print(f"{target.relative_to(ROOT)}  {len(files)} files, {target.stat().st_size // 1024} KB")
print("sha256", hashlib.sha256(target.read_bytes()).hexdigest())
