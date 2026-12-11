"""Module entrypoint for `python -m fluid_seal`."""
from __future__ import annotations

import sys

from fluid_seal.cli import main

if __name__ == "__main__":
    sys.exit(main())
