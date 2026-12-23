"""Search by meaning beside search by words, with a pretend model that knows a
few synonyms. The real one is measured in tests/desktop/test_meaning.py."""
import hashlib
import io
import tarfile

import numpy as np
import pytest

from chronos import forget, meaning, memory

FETCH = meaning.Meaning.fetch                # the real one: conftest swaps it for one that refuses
ALIKE = [{"allergic", "allergy", "eat", "food", "peanuts"}, {"flat", "rent", "landlord"}, {"job", "work", "shift"},
         {"sister", "sibling"}, {"invoice", "bill"}]


class Pretend:
    """Same subject, same direction."""
    def __init__(self):
        self.asked, self.broken = [], False

    def here(self):
        return True

    def embed(self, texts):
        if self.broken:
            raise RuntimeError("no")
        self.asked += texts
        out = np.zeros((len(texts), 40), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in memory._WORD.findall(t.lower()):
                if w in memory.STOP:
                    continue
                k = next((n for n, s in enumerate(ALIKE) if w in s), None)
                out[i, k if k is not None else 10 + int(hashlib.md5(w.encode()).hexdigest(), 16) % 30] += 3 if k is not None else 0.3
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    (v / "Priya.md").write_text("# Priya\n\n- Allergic to peanuts\n- Lives in Leeds\n")
    (v / "Home.md").write_text("# Home\n\n- The landlord is Tom\n- Boiler serviced in May\n")
    return v


@pytest.fixture
def model():
    return Pretend()


@pytest.fixture
def index(vault, model, tmp_path):
    return memory.MemoryIndex(vault, db=tmp_path / "m.db", conversations=tmp_path / "c", model=model)


def test_finds_what_words_alone_cant(index, tmp_path):
    by_words = memory.MemoryIndex(index.vault, db=tmp_path / "w.db", conversations=tmp_path / "c")
    assert by_words.search("what food is bad for her") == []
    [h] = index.search("what food is bad for her")
    assert h["title"] == "Priya" and h["snippet"] == "Allergic to peanuts" and h["how"] == "meaning"
    assert "close in meaning, not the same words" in memory.format_hits([h])


def test_both_ways_come_first_and_say_so(index):
    hits = index.search("landlord")
    assert hits[0]["title"] == "Home" and hits[0]["how"] in ("words", "both")
    assert "close in meaning" not in memory.format_hits(hits[:1])


def test_nothing_alike_is_still_nothing(index):
    assert index.search("invoice from the plumber") == []


def test_only_new_words_are_worked_out(index, vault, model):
    index.search("landlord")
    first = len(model.asked)
    (vault / "Home.md").write_text((vault / "Home.md").read_text() + "- Bins go out on Tuesday\n")
    index._fresh_at = 0
    index.search("landlord")
    assert model.asked[first:] == ["Home: Bins go out on Tuesday", "landlord"]


def test_a_broken_model_leaves_the_word_search(index, model):
    model.broken = True
    assert index.search("landlord")[0]["title"] == "Home"


def test_without_the_model_its_the_word_search_and_says_so(vault, tmp_path):
    ix = memory.MemoryIndex(vault, db=tmp_path / "w.db", conversations=tmp_path / "c")
    assert ix.search("landlord")[0]["how"] == "words" and ix.learn() == 0
    assert ix.stats()["meaning"] == "waiting" and ix.stats()["to_learn"] == 4


def test_forget_offers_what_only_means_the_same_but_never_picks_it(index):
    index.search("x y")
    f = forget.find(index, "food allergy")
    assert [(c.text, c.sure) for c in f.things] == [("- Allergic to peanuts", False)]
    assert "without the words" in forget.listed(f)
    assert "Say which items" in forget.check({"find": f.id}) and forget.check({"find": f.id, "items": [1]}) == ""


# ---- fetching it ----------------------------------------------------------------------------

def test_a_download_that_isnt_the_model_is_thrown_away(tmp_path, monkeypatch):
    monkeypatch.setattr(meaning.Meaning, "fetch", FETCH)       # but nowhere near the internet
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for n in ("onnx/model.onnx", "onnx/tokenizer.json", "../evil"):
            info = tarfile.TarInfo(n)
            info.size = 3
            t.addfile(info, io.BytesIO(b"abc"))
    raw = buf.getvalue()
    monkeypatch.setattr(meaning.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(raw))
    m = meaning.Meaning(tmp_path / "models" / "x")
    with pytest.raises(meaning.MeaningError, match="isn't the model"):
        m.fetch()
    assert not m.here() and list((tmp_path / "models").iterdir()) == []
    monkeypatch.setattr(meaning, "ARCHIVE", hashlib.sha256(raw).hexdigest())
    m.fetch()
    assert m.here() and sorted(p.name for p in m.folder.iterdir()) == ["model.onnx", "tokenizer.json"]
    assert not (tmp_path / "evil").exists()
    with pytest.raises(meaning.MeaningError, match="damaged"):       # the files inside are checked too, before use
        m.embed(["hello"])
    assert not m.here()                                              # so it's fetched again


def test_no_connection_is_said_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(meaning.Meaning, "fetch", FETCH)

    def down(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(meaning.urllib.request, "urlopen", down)
    with pytest.raises(meaning.MeaningError, match="couldn't be downloaded"):
        meaning.Meaning(tmp_path / "x").fetch()
