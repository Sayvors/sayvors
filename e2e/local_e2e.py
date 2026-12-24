#!/usr/bin/env python3
"""Backwards-compatible entry point for the local E2E suite.

The suite now lives in the ``e2e`` package. Prefer:

    python e2e                # every check
    python e2e --mcp          # one area (see --list)
    python e2e --list

This shim keeps ``python e2e/local_e2e.py`` working.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from e2e.cli import main

if __name__ == "__main__":
    sys.exit(main())
