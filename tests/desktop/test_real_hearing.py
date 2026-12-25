"""Talking over Chronos with the real speech recognition (Whisper small.en,
the one your PC uses, here on the processor). About 480 MB, so an ordinary
`pytest` run skips it. The rest of the chain is real too: the speech detector,
the echo canceller, and who a sentence is for."""
import os
import sys
import time
import types
from pathlib import Path

import numpy as np
import pytest

if not os.environ.get("CHRONOS_REAL_DESKTOP"):
    pytest.skip("downloads the speech model (set CHRONOS_REAL_DESKTOP=1)", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).parents[1]))
from chronos import app, console, gate, risk, turns, words
from chronos.ears import Ears
from test_natural_voice import CHRONOS, alone, at_the_desk


@pytest.fixture(scope="module")
def ears():
    e = Ears({"stt_model": "small.en", "stt_device": "cpu", "name": "Chronos", "user_name": "Sam"})
    try:
        e.warm()
    except Exception as err:
        if any(w in str(err).lower() for w in ("connect", "timed out", "offline", "huggingface", "50", "429")):
            pytest.skip(f"the speech model couldn't be downloaded: {err}")
        raise
    return e


@pytest.fixture(scope="module")
def voice():
    return turns.Voice()


def hear(ears, voice, mic, ref):
    """[(when it began, its words, over Chronos?)]"""
    voice.reset()
    L, out = turns.Listener(voice), []
    for i in range(0, mic.size - 511, 512):
        for kind, s, *rest in L.feed(mic[i:i + 512], ref[i:i + 512]):
            if kind == "words":
                t = time.perf_counter()
                L.words(s, rest[1], ears.transcribe(rest[0]))
                print(f"  {rest[0].size / 16000:.1f} s understood in {time.perf_counter() - t:.1f} s")
            elif kind == "end":
                out.append((round(s.start * .032, 1), rest[0], s.over))
                print(" ", out[-1])
    return L, out


def test_interruptions_are_understood_over_its_own_voice(ears, voice):
    line = types.SimpleNamespace(pending=None, cfg={"quit_phrases": []}, mic_mode="open", mouth=types.SimpleNamespace(
        pc=types.SimpleNamespace(said=list(CHRONOS.values()), saying=CHRONOS["chronos4"])))
    whose = lambda text: app.Chronos._for_whom(line, text, True)
    L, out = hear(ears, voice, *at_the_desk({5.0: "stop", 7.5: "right", 9.8: "wait", 13.0: "cstop"}))
    assert L.sure and len(out) == 4 and all(over for _, _, over in out)
    stop, right, wait, cstop = (t for _, t, _ in out)
    assert console.match(stop) == "stop" and whose(stop) == ""
    assert whose(right) == "nod"
    assert "friday" in wait.lower() and whose(wait) == ""
    assert whose(cstop) == "" and turns.hush(console.wake_split(cstop)[1] or cstop)


def test_it_hears_nothing_when_nobody_speaks(ears, voice):
    L, out = hear(ears, voice, *at_the_desk(echo=2.5))
    assert L.sure and out == []


def test_a_thought_with_a_pause_in_it_is_one_sentence(ears, voice):
    x = alone("half2", .9, "who")
    _, out = hear(ears, voice, x, np.zeros_like(x))
    assert len(out) == 1 and "thinking" in out[0][1].lower() and "night" in out[0][1].lower()


def test_yes_by_name_is_understood_as_one(ears, voice):
    x = alone("cyes")
    _, out = hear(ears, voice, x, np.zeros_like(x))
    assert gate.judge_overheard(out[0][1], risk.HIGH)[0] == "yes", out
    x = alone("yes")
    _, out = hear(ears, voice, x, np.zeros_like(x))
    assert gate.judge_overheard(out[0][1], risk.HIGH)[0] != "yes", out


def test_names_it_knows_are_written_right(ears):
    """"Angosie and Shiv on", until it has been told who they are."""
    x, before = alone("names"), ears.prompt
    many = ["Tadhg", "Ngozi", "Aoife", "Siobhan", "Xiomara", "Zabra", "Rowan", "Greta", "Lars", "Noor", "Pablo", "Mei",
            "Ingrid", "Omar", "Beatriz", "Femi", "Declan", "Isla", "Yusuf", "Fatima", "Dmitri", "Elena", "Marcus", "Hannah",
            "Priya", "Joao", "Wren", "Anselm", "Tove", "Kwame", "Leif", "Oona", "Ravi", "Sunniva", "Teodor", "Uma",
            "Viggo", "Wanjiru", "Yara", "Zdenka", "Bram", "Cillian", "Dagny", "Emre", "Farida", "Gwen", "Hideo"]
    try:
        t = time.perf_counter()
        print("  not told:", ears.transcribe(x), f"({time.perf_counter() - t:.1f} s)")
        ears.know(many)
        words.ready(["Siobhan = shi-vawn"])               # (on some processors it's Shivon, shown the name or not)
        t = time.perf_counter()
        said = ears.transcribe(x)
        print("  told:", said, f"({time.perf_counter() - t:.1f} s)")
        assert "Ngozi" in said and "Siobhan" in said
        for name in ("wait", "who", "cyes", "half2"):                  # and nobody turns up who wasn't mentioned
            said = ears.transcribe(alone(name))
            print(" ", said)
            assert said and not any(n in said for n in many)
        assert console.wake_split(ears.transcribe(alone("cyes")))[0]
        for i, level, seed in ((0, .004, 7), (1, .02, 7), (2, .06, 7), (1, .02, 8), (1, .03, 9), (2, .02, 10)):      # a fan, a tap, a truck outside
            hum = np.random.default_rng(seed).standard_normal(48000).astype(np.float32)
            hum = np.convolve(hum, np.ones(1 + 8 * i) / (1 + 8 * i) ** .5, "same").astype(np.float32) * level
            t = time.perf_counter()
            said = ears.transcribe(hum)
            print("  noise:", repr(said), f"({time.perf_counter() - t:.1f} s)")
            assert not any(n in said for n in many)
    finally:
        ears.prompt = before
        words.ready([])
