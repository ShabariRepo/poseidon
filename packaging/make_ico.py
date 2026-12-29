"""Write packaging/windows/poseidon.ico from the app icon (the installer's own icon)."""
from pathlib import Path

from PIL import Image

root = Path(__file__).resolve().parent.parent
src = root / "poseidon" / "static" / "img" / "icon-512.png"
Image.open(src).save(root / "packaging" / "windows" / "poseidon.ico",
                     sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
