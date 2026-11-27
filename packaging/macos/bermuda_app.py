"""The entry script of Bermuda.app. PyInstaller needs a script, not a module with relative imports."""

import sys

from bermuda.desktop import main

sys.exit(main())
