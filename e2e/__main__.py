"""Run the local E2E suite: ``python e2e`` or ``python -m e2e``."""
import sys
from pathlib import Path

if __package__:
    from .cli import main
else:
    # ``python e2e`` executes this file as a script (no package context).
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from e2e.cli import main

if __name__ == "__main__":
    sys.exit(main())
