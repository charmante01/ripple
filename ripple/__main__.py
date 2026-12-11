"""Loopback-only launcher for the single-user app."""

import argparse
import uvicorn

from .api import create_app


def main():
    parser = argparse.ArgumentParser(description="Ripple local workspace")
    parser.add_argument("--database", help="Persistent .rl project file (default: data/ripple.rl)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--empty", action="store_true", help="Start without demo data if the store is new")
    args = parser.parse_args()
    uvicorn.run(create_app(args.database, demo=not args.empty), host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
