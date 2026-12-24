import ctypes, sys, threading, time, platform, os
sys.path[:0] = ["tests", "."]
import numpy as np
from chronos import sound
print("machine", platform.processor(), os.cpu_count(), flush=True)
sound.keep_up()
x = np.random.default_rng(0).normal(size=512)
k = ctypes.windll.kernel32
k.GetCurrentThread.restype = ctypes.c_void_p; k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
def spin(done):
    while not done.is_set(): sum(range(2000))
def measure(prio, turn, others=1):
    out = []
    def go():
        print_ok = k.SetThreadPriority(k.GetCurrentThread(), prio)
        for _ in range(400):
            a = time.perf_counter(); np.fft.rfft(x); out.append(time.perf_counter() - a)
            if _ % 8 == 0: time.sleep(.001)
    sys.setswitchinterval(turn); done = threading.Event()
    b = [threading.Thread(target=spin, args=(done,), daemon=True) for _ in range(others)]
    [t.start() for t in b]; t = threading.Thread(target=go); t.start(); t.join(); done.set(); [t.join() for t in b]
    out.sort(); return "%.2f/%.2f/%.2f" % (out[200] * 1000, out[360] * 1000, out[-2] * 1000)
for turn in (.0002, .001, .00005):
    for prio in (0, 2, 15):
        print("HAND turn", turn, "priority", prio, "ms median/p90/worst", measure(prio, turn), "| two busy", measure(prio, turn, 2), flush=True)
