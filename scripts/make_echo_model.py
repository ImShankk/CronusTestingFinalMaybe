"""Builds chronos/echo.onnx: the sums of chronos/echo.py as one native call.

Not needed to run Chronos. Only after changing `Echo._step` or `_compare`,
which say the same in numpy (tests/test_natural_voice.py compares the two):

    pip install onnx
    python scripts/make_echo_model.py

Why: numpy hands Python to other threads at every step on more than 500
numbers, some twenty times for each 32 ms of sound. Beside a busy thread it's
a millisecond or more before it gets it back each time, so on a slow PC the
listening fell seconds behind. One call has to wait only once.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chronos.echo import LATELY, N, PARTS, SLIP  # noqa: E402

F = N + 1                                             # frequencies; a spectrum is 2 F numbers: real, then imaginary
FLOAT, INT, BOOL = TensorProto.FLOAT, TensorProto.INT64, TensorProto.BOOL


class Graph:
    """Just enough to write sums as sums."""
    count = 0

    def __init__(self):
        self.nodes = []

    def op(self, kind, *inputs, **attrs) -> "V":
        Graph.count += 1
        out = f"v{Graph.count}"
        self.nodes.append(helper.make_node(kind, [self(x).name for x in inputs], [out], **attrs))
        return V(self, out)

    def __call__(self, x) -> "V":
        if isinstance(x, V):
            return x
        Graph.count += 1
        a = np.asarray(x)
        a = a.astype(np.int64 if a.dtype.kind == "i" else np.float32)
        self.nodes.append(helper.make_node("Constant", [], [f"c{Graph.count}"], value=numpy_helper.from_array(a)))
        return V(self, f"c{Graph.count}")

    def cat(self, *xs, axis=0):
        return self.op("Concat", *xs, axis=axis)

    def name(self, x, name: str):
        self.nodes.append(helper.make_node("Identity", [x.name], [name]))


class V:
    def __init__(self, g: Graph, name: str):
        self.g, self.name = g, name

    def __add__(self, o): return self.g.op("Add", self, o)
    def __sub__(self, o): return self.g.op("Sub", self, o)
    def __mul__(self, o): return self.g.op("Mul", self, o)
    def __truediv__(self, o): return self.g.op("Div", self, o)
    def __matmul__(self, o): return self.g.op("MatMul", self, o)
    def __lt__(self, o): return self.g.op("Less", self, o)
    def __gt__(self, o): return self.g.op("Greater", self, o)
    def __rsub__(self, o): return self.g(o) - self
    def __rtruediv__(self, o): return self.g(o) / self
    __radd__, __rmul__ = __add__, __mul__

    def max(self, o): return self.g.op("Max", self, o)
    def min(self, o): return self.g.op("Min", self, o)
    def where(self, a, b): return self.g.op("Where", self, a, b)
    def abs(self): return self.g.op("Abs", self)
    def peak(self): return self.g.op("ReduceMax", self, keepdims=0)

    def sum(self, axis: int | None = None):
        axes = [] if axis is None else [self.g(np.array([axis]))]
        return self.g.op("ReduceSum", self, *axes, keepdims=0)

    def part(self, a, b, axis=0):                     # x[a:b]
        one = lambda v: v if isinstance(v, V) else np.array([v])
        return self.g.op("Slice", self, one(a), one(b), np.array([axis]))


def io(name, kind, shape):
    return helper.make_tensor_value_info(name, kind, shape)


def transforms(g: Graph) -> tuple[V, V]:
    """rfft and irfft of 2 N numbers, as matrices: x @ there, X @ back."""
    n = g.op("Range", 0, 2 * N, 1)
    k = g.op("Range", 0, F, 1)
    nk = g.op("Mul", g.op("Unsqueeze", n, np.array([1])), g.op("Unsqueeze", k, np.array([0])))
    turn = g.op("Cast", g.op("Mod", nk, 2 * N), to=FLOAT) * np.float32(2 * np.pi / (2 * N))
    cos, sin = g.op("Cos", turn), g.op("Sin", turn)
    there = g.cat(cos, 0. - sin, axis=1)
    twice = np.full((1, 2 * F), 2 / (2 * N), np.float32)
    twice[0, [0, N, F, F + N]] = 1 / (2 * N)
    return there, g.op("Transpose", there * twice, perm=[1, 0])


# What's kept from one step to the next, in this order (chronos/echo.py: Echo.STATE)
STATE = {"X": (PARTS, 2 * F), "W": (PARTS, 2 * F), "P": (PARTS, F), "bands": (6, F), "times": (3, 2 * N),
         "ola": (N,), "was": (), "level": ()}


def step(there: V, back: V, known: V, knows: V):
    """One step of 16 ms: Echo._step, line for line."""
    g = Graph()
    s = {k: V(g, f"{k}_in") for k in STATE}
    there, back, known, knows = (V(g, x.name) for x in (there, back, known, knows))
    mic, played = V(g, "mic_step"), V(g, "played_step")
    re, im = (lambda x: x.part(0, F, -1)), (lambda x: x.part(F, 2 * F, -1))
    power = lambda x: re(x) * re(x) + im(x) * im(x)
    row = lambda x, i: g.op("Gather", x, i, axis=0)
    up = lambda x: g.op("Unsqueeze", x, np.array([0]))
    stack = lambda *xs: g.cat(*map(up, xs))
    later = back.part(N, 2 * N, 1)                    # the last N samples of what comes back
    # 1
    x = g.cat(row(s["times"], 0).part(N, 2 * N), played)
    X = g.cat(up(x @ there), s["X"].part(0, PARTS - 1))
    loud = power(X)
    through = lambda W: g.cat((re(X) * re(W) - im(X) * im(W)).sum(0), (re(X) * im(W) + im(X) * re(W)).sum(0))
    both = stack(through(s["W"]), through(known)) @ later
    y = row(both, 0)
    should = knows.where(row(both, 1), y)
    e = mic - y
    es = g.cat(row(s["times"], 1).part(N, 2 * N), e)
    ys = g.cat(row(s["times"], 2).part(N, 2 * N), y)
    window = np.sqrt(np.hanning(2 * N + 1)[:-1]).astype(np.float32)
    E = e @ there.part(N, 2 * N)
    SY = (stack(es, ys) * window) @ there
    S, Y = row(SY, 0), row(SY, 1)
    # 2
    noise, left, R, Eb, Yb, gain0 = (row(s["bands"], i) for i in range(6))
    tiny = 1e-15
    noise = (.7 * noise + .3 * power(E)).max(tiny)
    PX = s["P"] * loud
    mu = 1. / (PX.sum(0) + .2 * noise + 1e-9)
    muE = g.cat(mu, mu) * E
    G = g.cat((re(X) * re(muE) + im(X) * im(muE)) * s["P"], (re(X) * im(muE) - im(X) * re(muE)) * s["P"], axis=1)
    G = (G @ back.part(0, N, 1)) @ there.part(0, N)
    # 3
    Eb = (.55 * Eb + .45 * power(S)).max(tiny)
    Yb = (.55 * Yb + .45 * power(Y)).max(tiny)
    seen = Eb / (Yb + 1e-9)
    left = (Yb > 1e-5).where((seen < left).where(.86 * left + .14 * seen, (left * 1.016).min(seen)), left)
    R = (left * Yb).max(.63 * R).max(tiny)
    gain = (1. - 3. * R / (Eb + 1e-9)).max(.05)
    gain = (gain > gain0).where(.4 * gain0 + .6 * gain, gain)
    out = ((S * g.cat(gain, gain)) @ back) * window
    peak = played.abs().peak()
    a = (peak.max(s["was"]) > 1e-4).where(np.float32(.9984), np.float32(1))
    W = (s["W"] + G) * a
    P = s["P"] * (a * a) * (1. - .5 * (PX * mu)) + (1. - a * a) * power(W)
    done = out.part(0, N) + s["ola"]
    level = g.op("Sqrt", (y * y).sum() / float(N)).max(.8 * s["level"])
    after = {"X": X, "W": W, "P": P, "bands": stack(noise, left, R, Eb, Yb, gain), "times": stack(x, es, ys),
             "ola": out.part(N, 2 * N), "was": peak, "level": level}
    for k, v in {**{f"{k}_out": v for k, v in after.items()},
                 "clean_step": done, "y_step": y, "should_step": should, "level_step": level}.items():
        g.name(v, k)
    return helper.make_graph(
        g.nodes, "step",
        [io(f"{k}_in", FLOAT, sh) for k, sh in STATE.items()] + [io("mic_step", FLOAT, [N]), io("played_step", FLOAT, [N])],
        [io(f"{k}_out", FLOAT, sh) for k, sh in STATE.items()]
        + [io("clean_step", FLOAT, [N]), io("y_step", FLOAT, [N]), io("should_step", FLOAT, [N]), io("level_step", FLOAT, [])])


def echo_graph():
    g = Graph()
    there, back = transforms(g)
    body = step(there, back, V(g, "known"), V(g, "knows"))
    each = ["clean", "y", "should", "levels"]
    g.nodes.append(helper.make_node("Scan", [*STATE, "mic", "played"], [f"{k}_after" for k in STATE] + each,
                                    body=body, num_scan_inputs=2))
    return helper.make_graph(
        g.nodes, "echo",
        [io("mic", FLOAT, ["steps", N]), io("played", FLOAT, ["steps", N]), io("known", FLOAT, STATE["W"]),
         io("knows", BOOL, []), *(io(k, FLOAT, sh) for k, sh in STATE.items())],
        [*(io(k, FLOAT, ["steps", N]) for k in each[:3]), io("levels", FLOAT, ["steps"]),
         *(io(f"{k}_after", FLOAT, sh) for k, sh in STATE.items())])


def compare_graph():
    """Echo._compare: how much later is `came` than `should`, over the last n samples?"""
    g = Graph()
    at, n = V(g, "at"), V(g, "n")
    since = g.op("Cast", g.op("GreaterOrEqual", g.op("Range", 0, LATELY - 1, 1), g.op("Sub", LATELY, n)), to=FLOAT)

    def spectrum(name):
        x = V(g, name)
        x = g.cat(x.part(at, LATELY), x.part(0, at))
        x = (x.part(1, LATELY) - x.part(0, LATELY - 1)) * since
        return (x * x).sum(), g.op("DFT", g.op("Reshape", x, np.array([1, -1, 1])), LATELY, axis=1)
    (aa, A), (bb, B) = spectrum("came"), spectrum("should")
    ar, ai, br, bi = (z.part(i, i + 1, 2) for z in (A, B) for i in (0, 1))
    c = g.op("DFT", g.cat(ar * br + ai * bi, ai * br - ar * bi, axis=2), axis=1, inverse=1)
    c = g.op("Reshape", c.part(0, 1, 2), np.array([-1]))
    c = g.cat(c.part(LATELY - SLIP, LATELY), c.part(0, SLIP + 1)) / (g.op("Sqrt", aa * bb) + 1e-12)
    g.name(g.op("ArgMax", c, axis=0, keepdims=0), "best")
    g.name(c.peak(), "alike")
    g.name(g.op("Gather", c, SLIP), "alike_now")
    return helper.make_graph(
        g.nodes, "compare",
        [io("came", FLOAT, [LATELY]), io("should", FLOAT, [LATELY]), io("at", INT, [1]), io("n", INT, [1])],
        [io("best", INT, []), io("alike", FLOAT, []), io("alike_now", FLOAT, [])])


def main():
    for graph, name in ((echo_graph(), "echo.onnx"), (compare_graph(), "echo_compare.onnx")):
        m = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8, producer_name="chronos")
        onnx.checker.check_model(m)
        path = Path(__file__).resolve().parents[1] / "chronos" / name
        path.write_bytes(m.SerializeToString())
        print(path.name, path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
