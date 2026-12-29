"""PyInstaller entry point for the double-click app (packaging/poseidon-app.spec)."""
import sys

from poseidon.desktop import run

if __name__ == "__main__":
    sys.exit(run())
