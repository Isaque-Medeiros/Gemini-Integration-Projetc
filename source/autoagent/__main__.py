"""Permite ``python -m autoagent ...`` (equivalente a ``python cli.py ...``)."""

import sys

from autoagent.cli_main import main

if __name__ == "__main__":
    sys.exit(main())
