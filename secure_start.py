"""Compatibility entry point. Use python manage.py runhttps in the project terminal."""

import sys

from manage import main

if __name__ == "__main__":
    sys.argv[1:] = ["runhttps", *["--prepare-only" if arg in ("--setup-only", "--preflight")
                                 else arg for arg in sys.argv[1:]]]
    main()
