"""Backwards-compatible entry point. The real CLI lives in src.cli."""

from src.cli import app

if __name__ == "__main__":
    app()
