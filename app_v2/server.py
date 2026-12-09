"""Entry point: app_v2/.venv/bin/python app_v2/server.py [--port N] [--database NAME] [--no-browser]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from caretrack.serving import main

if __name__ == "__main__":
    raise SystemExit(main())
