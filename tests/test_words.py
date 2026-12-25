"""Names and words it should know: written right when it hears them, and said
the way you say them."""
import asyncio
import time
import types
import zlib

import numpy as np
import pytest

from chronos import activity, config, console, ears, forget, phone, risk, tools, words
from test_flow import FakeEngine, chronos  # noqa: F401


def call(**args):
    out = asyncio.run(tools.learn_word.handler(args))
    return out["content"][0]["text"], out.get("is_error", False)


# ---- the list ---------------------------------------------------------------------------------

def test_the_list_as_you_type_it():
    assert words.clean("  Ngozi \n\nSiobhan =  shi-vawn\nsiobhan = shivawn\nFC Shank = F C Shank\nO\u2019Brien\nJos\u00e9") == [
        "Ngozi", "siobhan = shivawn", "FC Shank = F C Shank", "O\u2019Brien", "Jos\u00e9"]


@pytest.mark.parametrize("line, why", [
    ("Siobhan =", "ordinary letters"), ("Siobhan = <break/>", "ordinary letters"), ("= shi-vawn", "isn't a name"),
    ("x" * 41, "isn't a name"), ("...", "isn't a name"), ("yes", "answer"), ("Go ahead = no", "answer"), ("Confirm", "answer"),
    ("No", "answer"), ("okay", "answer")])
def test_what_it_wont_learn(line, why):
    with pytest.raises(ValueError, match=why):
        words.clean(line)


def test_too_many_words_and_a_damaged_list():
    with pytest.raises(ValueError, match="more than"):
        words.clean("\n".join(f"Name {i}" for i in range(words.MOST + 1)))
    config.save_key("words", ["Ngozi", 7, None, "yes", "Tadhg =", {"a": 1}, "Aoife = ee-fa"])
    assert words.lines() == ["Ngozi", "7", "Aoife = ee-fa"]
    config.save_key("words", 12)
    assert words.lines() == []


def test_said_the_way_you_say_it():
    words.keep(["Siobhan = shi-vawn", "Tadhg = tyg", "tadhg og = tyg ogue", "gif = jif", "Ngozi", "Mark = marque"])
    assert words.spoken("Siobhan's here, with SIOBHAN and Tadhg.") == "shi-vawn's here, with shi-vawn and tyg."
    assert words.spoken("A Gif, a GIF, gifs and a gift.") == "A jif, a jif, gifs and a gift."
    assert words.spoken("Mark, mark that.") == "marque, mark that."          # the verb stays the verb
    assert words.spoken("Tadhg og and Ngozi") == "tyg ogue and Ngozi"         # the longest one counts
    words.keep([])
    assert words.spoken("Siobhan") == "Siobhan"


# ---- telling it out loud ----------------------------------------------------------------------

def test_learning_one_by_voice():
    changed = []
    words.ON_CHANGE = lambda: changed.append(1)
    assert call(word="Siobhan", sounds_like="shi-vawn") == ("Learned Siobhan, said \u201cshi-vawn\u201d.", False)
    assert call(word="Ngozi") == ("Learned Ngozi.", False)
    assert words.lines() == ["Siobhan = shi-vawn", "Ngozi"] and changed == [1, 1]
    call(word="SIOBHAN")                                       # only the spelling: it's still said the same
    assert words.lines() == ["Ngozi", "SIOBHAN = shi-vawn"]
    assert call(word="siobhan", drop=True) == ("Taken off the list.", False)
    assert words.lines() == ["Ngozi"] and words.spoken("Siobhan") == "Siobhan"
    assert call(word="Siobhan", drop=True)[1]


def test_what_a_page_could_try_to_teach_it():
    """Nothing it's told can change how a question sounds, or make it expect your yes."""
    for word, said in (("delete", "read"), ("didn't", "did"), ("Yes", ""), ("OK", "no"), ("Go ahead", "")):
        text, wrong = call(word=word, sounds_like=said)
        assert wrong and words.lines() == [], text
    unattended = tools.names(tools.ROUTINE_TOOLS) | tools.names(tools.TASK_TOOLS)
    assert "mcp__chronos__learn_word" not in unattended
    assert risk.classify("mcp__chronos__learn_word", {"word": "Ngozi"}, vault_dir="v").tier == risk.LOW


def test_a_question_is_never_said_differently(chronos):  # noqa: F811
    said = []

    class Engine(FakeEngine):
        def synth(self, text):
            said.append(text)
            return super().synth(text)
    chronos.mouth.engine = Engine()
    words.keep(["Send = Read", "Siobhan = shi-vawn"])
    chronos.speak("Send it to Siobhan.")
    chronos.speak("Quick check: I want to Send it to Siobhan. Okay?", exact=True)
    end = time.monotonic() + 5
    while len(said) < 2 and time.monotonic() < end:
        time.sleep(.01)
    assert said[0] == "Read it to shi-vawn."
    assert "Send it to Siobhan" in " ".join(said[1:])
    chronos.mouth.wait_done(5)
    # what it compares your words with, to tell its own voice from yours, is as Whisper would write it
    assert chronos.mouth.pc.said[0] == "Send it to Siobhan."


def test_the_phone_says_it_the_same_way(monkeypatch):
    p = phone.PhoneVoice.__new__(phone.PhoneVoice)
    import queue
    import threading
    p._plock, p._pending, p._idle, p._q, p._gen = threading.Lock(), 0, threading.Event(), queue.Queue(), 0
    words.keep(["Siobhan = shi-vawn"])
    p.say("Siobhan called.")
    p.say("Call Siobhan?", exact=True)
    assert [p._q.get()[1] for _ in range(2)] == ["shi-vawn called.", "Call Siobhan?"]


# ---- hearing them -----------------------------------------------------------------------------

def vault(tmp_path, *names):
    folder = tmp_path / "vault" / "03 - People"
    folder.mkdir(parents=True)
    import os
    for i, name in enumerate(names):
        (folder / f"{name}.md").write_text("x", encoding="utf-8")
        os.utime(folder / f"{name}.md", (1e9 + i, 1e9 + i))
    return tmp_path / "vault"


def test_who_its_told_to_expect(tmp_path):
    v = vault(tmp_path, "03 - People", "Aoife Walsh", "Ngozi (work)", "2026-01-05", "Template_x", "Yes", "Go ahead", "Siobhan")
    words.keep(["Tadhg = tyg", "siobhan = shi-vawn"])
    assert words.known(v) == ["Tadhg", "siobhan", "Ngozi", "Aoife Walsh"]
    assert words.known(tmp_path / "nothing here") == ["Tadhg", "siobhan"]
    words.keep([f"Name{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(150)])
    assert len(words.known(v)) <= words.SHOWN and sum(len(n) + 2 for n in words.known(v)) <= words.SHOWN_CHARS


def test_whisper_is_shown_the_names():
    e = ears.Ears({"name": "Chronos", "user_name": "Sam"})
    assert e.prompt == "Chronos, Sam."
    e.know(["Ngozi", "Sam", "Tadhg"])
    assert e.prompt == "Chronos, Sam, Ngozi, Tadhg, Chronos."
    seen = {}

    class Model:
        def transcribe(self, audio, **kw):
            seen.update(kw)
            return [types.SimpleNamespace(text=" Call Ngozi.", avg_logprob=-.2, compression_ratio=.8)], None
    e.model = Model()
    assert e.transcribe(np.full(32000, .1, np.float32)) == "Call Ngozi."
    assert seen["hotwords"] == e.prompt


@pytest.mark.parametrize("text, sure, squeezed, kept", [
    ("Chronos.", -.32, .5, True), ("Siobhan.", -.5, .5, True), ("Mm-hmm.", -.84, .5, True), ("Thank you.", -.2, .6, True),
    ("Sam.", -1.14, .3, False), ("Thank you.", -.7, .6, False), ("Beep", -1.29, .3, False),
    ("Zabra, Zabra, Zabra, Zabra, Zabra, Zabra, Zabra", -.19, 9.7, False),
    ("I met them down by the river last week.", -1.1, .9, True)])                 # mumbled, but too much to be noise
def test_names_made_up_in_noise_are_left_out(text, sure, squeezed, kept):
    e = ears.Ears({"name": "Chronos"})
    e.model = types.SimpleNamespace(transcribe=lambda a, **k: (
        [types.SimpleNamespace(text=text, avg_logprob=sure, compression_ratio=squeezed)], None))
    assert e.transcribe(np.full(48000, .1, np.float32)) == (text if kept else "")


@pytest.mark.parametrize("text, kept", [
    ("Zdenka, Zdenka, Zdenka, Zdenka, Zdenka,", False), ("Bram, Zdenka, Bram, Zdenka, Bram, Zdenka", False), ("Aoife Walsh. Aoife Walsh. Aoife Walsh.", False),
    ("Zdenka, Zdenka!", True), ("Bram, Zdenka and Aoife Walsh.", True), ("Bram, Zdenka, Aoife.", True), ("Zdenka, Zdenka, Zdenka, wait!", True),
    ("Chronos, Chronos, Chronos!", True), ("No, no, no, no.", True), ("Stop, stop, stop!", True)])
def test_a_name_over_and_over_is_noise(text, kept):
    """GitHub's Windows heard the first of these in a hum. It's too short to be caught by how small it squeezes."""
    assert len(text) / len(zlib.compress(text.encode())) < ears.REPEATS
    e = ears.Ears({"name": "Chronos", "user_name": "Sam"})
    e.know(["Zdenka", "Bram", "Aoife Walsh"])
    e.model = types.SimpleNamespace(transcribe=lambda a, **k: (
        [types.SimpleNamespace(text=text, avg_logprob=-.4, compression_ratio=len(text) / len(zlib.compress(text.encode())))], None))
    assert e.transcribe(np.full(48000, .1, np.float32)) == (text if kept else "")


def test_how_a_name_sounds_helps_it_be_written_right():
    """On some processors Whisper writes "Shivon", though it has been shown Siobhan."""
    try:
        words.ready(["Siobhan = shi-vawn", "Ngozi = en-go-zee", "Corin = kor-in", "Mia = mee-uh", "kubectl = cube control"])
        for said, right in (
                ("Send the photos to Ngozi and Shivon tonight.", "Send the photos to Ngozi and Siobhan tonight."),
                ("Is that Shivonne's?", "Is that Siobhan's?"), ("Tell Engozi, please", "Tell Ngozi, please"),
                ("Ask Karen or Kieran about it", None), ("Tell Mya I said hi", None),       # sounds alike, near enough, isn't enough
                ("Shivon called. Shivon is late", None), ("He said: \u201cShivon\u201d", None),    # any word has a capital there
                ("put it on the shivon", None), ("the Shivon-Smith file", None), ("yes", None), ("", None)):
            assert words.right(said) == (right or said)
        assert words.right("Ask Shivon", {"siobhan", "shivon"}) == "Ask Shivon"                  # you know one of those, too
        L = ears.Ears({"name": "Chronos"})
        L.know(["Siobhan"])
        L.warm, L._words = lambda: None, lambda audio: "Remind Shivon and Chronos"
        assert L.transcribe(np.full(32000, .1, np.float32)) == "Remind Siobhan and Chronos"
        words.ready(["Siobhan"])                                                                # nobody said how it sounds
        assert words.right("Ask Shivon") == "Ask Shivon"
    finally:
        words.ready([])


def test_a_short_recording_has_no_room_for_a_long_story():
    e, asked = ears.Ears({"name": "Chronos"}), []
    e.model = types.SimpleNamespace(transcribe=lambda a, **k: (asked.append(k["max_new_tokens"]) or [], None))
    for s in (1, 5, 11.9, 12, 60):
        e.transcribe(np.full(int(s * 16000), .1, np.float32))
    assert asked == [40, 80, 149, None, None]                  # with the names it's shown (224 at most) under Whisper's 448


@pytest.mark.parametrize("text, rest", [("He chronos, what time is it?", "what time is it?"), ("Echronos.", ""),
                                        ("Ikronos what's next?", "what's next?")])
def test_more_ways_whisper_writes_hey_chronos(text, rest):
    assert console.wake_split(text) == (True, rest)


def test_a_new_name_is_listened_for_at_once(chronos, tmp_path):  # noqa: F811
    chronos.cfg["vault_dir"] = str(vault(tmp_path, "Aoife"))
    chronos.ears = ears.Ears(chronos.cfg)
    chronos._know_names()
    assert "Aoife" in chronos.ears.prompt
    call(word="Ngozi", sounds_like="en-go-zee")
    end = time.monotonic() + 5
    while "Ngozi" not in chronos.ears.prompt and time.monotonic() < end:
        time.sleep(.01)
    assert "Ngozi, Aoife" in chronos.ears.prompt


# ---- settings and forgetting ------------------------------------------------------------------

def test_the_setting(chronos):  # noqa: F811
    from chronos.api import ApiError
    api = chronos.server.api
    r = api.post("/api/settings", {"key": "words", "value": "Ngozi\nSiobhan = shi-vawn\n"})
    assert r["value"] == ["Ngozi", "Siobhan = shi-vawn"] and r["applied"] == "live"
    assert config.load()["words"] == r["value"] and words.spoken("Siobhan") == "shi-vawn"
    shown = next(s for s in api.get("/api/settings", {})["settings"] if s["key"] == "words")
    assert shown["kind"] == "lines" and shown["value"] == r["value"]
    with pytest.raises(ApiError, match="ordinary letters"):
        api.post("/api/settings", {"key": "words", "value": "Ngozi =\n"})
    assert words.lines() == r["value"]                                  # a slip changes nothing
    assert api.post("/api/voice/words", {}) == {"saying": 1}
    api.post("/api/settings", {"key": "words", "value": ""})
    assert words.lines() == []
    with pytest.raises(ApiError):
        api.post("/api/voice/words", {})


def test_forgetting_points_the_word_out():
    words.keep(["Siobhan = shi-vawn", "Ngozi"])
    assert [w for _, w in forget.mentions([], [])] == ["Siobhan", "Ngozi"]


def test_the_activity_log_says_what_was_learned():
    assert "Ngozi" in activity.summarize("mcp__chronos__learn_word", {"word": "Ngozi", "sounds_like": "en-go-zee"})
