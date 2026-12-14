"""Optional shortcut for python manage.py runhttps."""

import sys

from manage import main

if __name__ == "__main__":
    sys.argv.insert(1, "runhttps")
    main()
