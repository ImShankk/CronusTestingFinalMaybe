"""Double-click (or launch at login) to start the Chronos desktop app.
Runs from anywhere: it puts this folder on the path and starts the app."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
sys.argv = [sys.argv[0], "desktop"] + sys.argv[1:]
from chronos.__main__ import main  # noqa: E402

sys.exit(main())
