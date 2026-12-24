"""The desktop app handing over to a newer copy of itself, with a stand-in for
that copy. Run by test_real_app.py: hand_over.py <folder of the stand-in>."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chronos import desktop, log  # noqa: E402

there = Path(sys.argv[1])
log.STATE_DIR = there
desktop.ROOT, desktop.pythonw, desktop.STAND_UP_S = there, lambda: sys.executable, 3
job = desktop.join_kill_on_close_job()
# what the app starts for itself (the engine) goes when it goes
subprocess.Popen([sys.executable, "-m", "chronos", "engine"], cwd=there)
sys.exit(desktop._hand_over(False, "tray", job))
