"""pytest plugin, temporary: if the test fails, print what the listener was given."""
import base64, zlib
import numpy as np, pytest
from chronos import turns
took = []
old = turns.Listener.feed
def feed(self, mic, played):
    ev = old(self, mic, played)
    took.append((np.array(mic, np.float32), np.array(played, np.float32), self.i, [(e[0]) for e in ev], bool(self.talking()), self.shift))
    return ev
turns.Listener.feed = feed
deaf = turns.Listener.deaf
turns.Listener.deaf = lambda self, n=1: (took.append((None, None, n, [], False, 0)), deaf(self, n))[1]
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    r = (yield).get_result()
    if r.when == "call" and (r.failed or __import__("os").environ.get("KEEP")):
        rows = [t for t in took if t[0] is not None]
        q = lambda k: (np.concatenate([t[k] for t in rows]).clip(-1, 1) * 32767).astype("<i2").tobytes()
        lens = np.array([t[0].size // 512 for t in rows], np.uint8).tobytes()
        for name, b in (("MIC", q(0)), ("PLAYED", q(1)), ("LENS", lens), ("TALK", bytes(t[4] for t in rows)),
                        ("EV", repr([(n, t[2], t[3], t[5]) for n, t in enumerate(took) if t[3] or t[5] or t[0] is None][:400]).encode())):
            s = base64.b64encode(zlib.compress(b, 9)).decode()
            for k in range(0, len(s), 4000): print(f"\nKEEP {name} {s[k:k+4000]}", flush=True)
