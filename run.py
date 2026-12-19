#!/usr/bin/env python3
"""Start Life-Link AI (API + dispatcher console + phone app) on one port.

    python run.py                      # http://localhost:8000
    python run.py --city kolkata       # hyderabad, kolkata, bengaluru or delhi
    python run.py --host 0.0.0.0       # reachable from a phone on your Wi-Fi

The API has no authentication. Only use --host 0.0.0.0 on a network you trust.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
DIST = ROOT / "frontend" / "dist"


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the Life-Link AI prototype.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--city", default="hyderabad", choices=["hyderabad", "kolkata", "bengaluru", "delhi"])
    ap.add_argument("--reload", action="store_true", help="auto-restart on code changes (development)")
    args = ap.parse_args()

    missing = [m for m in ("fastapi", "uvicorn", "scipy", "numpy", "pydantic") if importlib.util.find_spec(m) is None]
    if missing:
        print(f"Missing Python packages: {', '.join(missing)}\n"
              f"Install them with:\n  {sys.executable} -m pip install -r backend/requirements.txt")
        return 1

    if not DIST.is_dir():
        print("Note: frontend/dist was not found, so only the API will be served (docs at /docs).\n"
              "To build the screens: cd frontend && npm install && npm run build\n")

    os.environ["LIFELINK_CITY"] = args.city
    sys.path.insert(0, str(BACKEND))
    os.chdir(BACKEND)

    import uvicorn

    shown = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
    print(f"\nLife-Link AI  ({args.city}, simulated dispatch)\n"
          f"  Dispatcher console  http://{shown}:{args.port}/\n"
          f"  Phone app           http://{shown}:{args.port}/m\n"
          f"  API docs            http://{shown}:{args.port}/docs\n")
    if args.host == "0.0.0.0":
        print("  Listening on all interfaces. There is no login, so do not expose this to the internet.\n")
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
