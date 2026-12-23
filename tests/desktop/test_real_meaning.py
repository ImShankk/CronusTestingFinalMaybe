"""Search by meaning with the real model: fetched the way your PC fetches it,
then asked questions that don't use the notes' own words. About 80 MB, so an
ordinary `pytest` run skips it."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

if not os.environ.get("CHRONOS_REAL_DESKTOP"):
    pytest.skip("downloads the search model (set CHRONOS_REAL_DESKTOP=1)", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).parents[1]))
from chronos import meaning, memory
from sample_memory import ASK, NOTES, NOTHING, TALK

FETCH = meaning.Meaning.fetch                # the real one: conftest swaps it for one that refuses


def test_known_questions_against_a_made_up_vault(tmp_path, monkeypatch):
    monkeypatch.setattr(meaning.Meaning, "fetch", FETCH)
    vault, talk = tmp_path / "vault", tmp_path / "talk"
    talk.mkdir()
    for name, text in NOTES.items():
        (vault / name).parent.mkdir(parents=True, exist_ok=True)
        (vault / name).write_text(text, encoding="utf-8")
    for day, turns in TALK.items():
        noon = time.mktime(time.strptime(day + " 12", "%Y-%m-%d %H"))
        (talk / f"{day}.jsonl").write_text("".join(json.dumps({"t": noon + i, "you": you, "chronos": it}) + "\n"
                                                   for i, (you, it) in enumerate(turns)), encoding="utf-8")
    model = meaning.Meaning(tmp_path / "model")
    t = time.perf_counter()
    try:
        model.fetch()
    except meaning.MeaningError as e:
        if "couldn't be downloaded" in str(e):        # their server's trouble, not this version's
            pytest.skip(str(e))
        raise
    print(f"fetched in {time.perf_counter() - t:.1f} s")
    plain = memory.MemoryIndex(vault, db=tmp_path / "plain.db", conversations=talk, model=meaning.Meaning(tmp_path / "none"))
    index = memory.MemoryIndex(vault, db=tmp_path / "index.db", conversations=talk, model=model)

    def places(index):
        """Where the right answer came, for each question: 1 is first, 99 is nowhere."""
        out = []
        for question, answer in ASK:
            texts = [h["snippet"].replace("\x02", "").replace("\x03", "").lower() for h in index.search(question, 8)]
            out.append(next((i for i, x in enumerate(texts, 1) if answer.lower() in x), 99))
        return out

    words = places(plain)
    index.refresh()
    t = time.perf_counter()
    while index.learn(16):
        pass
    print(f"learned {index.stats()['sections']} sections in {time.perf_counter() - t:.1f} s")
    t = time.perf_counter()
    both = places(index)
    each = (time.perf_counter() - t) / len(ASK)
    empty = [q for q in NOTHING if index.search(q, 8)]
    top = lambda got, n: sum(p <= n for p in got)
    print(f"first / in the first three, of {len(ASK)}: words {top(words, 1)} / {top(words, 3)}, "
          f"with meaning {top(both, 1)} / {top(both, 3)}; {each * 1000:.0f} ms each; "
          f"{len(empty)} of {len(NOTHING)} questions with no answer got one: {empty}")
    assert top(both, 1) >= 30 and top(both, 3) >= 34 and len(empty) <= 5
    assert top(both, 1) > top(words, 1) + 5, "worth having"
    assert each < 0.25
