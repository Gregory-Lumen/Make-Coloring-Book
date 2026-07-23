"""Command-line entry point for running the local web application."""

import argparse
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv


def main() -> None:
    """Run the local ChompSaw web server."""
    parser = argparse.ArgumentParser(description="Run the ChompSaw pattern generator web app.")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind")
    parser.add_argument("--port", default=8000, type=int, help="Port to bind")
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Reload the server when source files change",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Load Azure settings from this env file without copying or printing its values",
    )
    args = parser.parse_args()

    env_file = args.env_file or os.environ.get("MAKE_COLORING_BOOK_ENV_FILE")
    if env_file:
        path = Path(env_file).expanduser()
        if not path.is_file():
            parser.error(f"Environment file not found: {path}")
        load_dotenv(path, override=False)

    uvicorn.run("web.app:app", host=args.host, port=args.port, reload=args.reload)
