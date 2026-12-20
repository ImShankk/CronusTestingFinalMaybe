"""The voice lab's intelligibility score: word error rate on spoken-form text."""
from voicelab.run import _wer, _words


def test_words_normalise_written_and_spoken_forms_alike():
    assert _words("Leaves at 6:15.") == _words("leaves at six fifteen")
    assert _words("The design review's at ten.") == ["the", "design", "review's", "at", "ten"]


def test_wer():
    ref = "the cheaper flight leaves at six".split()
    assert _wer(ref, ref) == 0
    assert _wer(ref, "the cheap flight leaves at six".split()) == 1 / 6       # one substitution
    assert _wer(ref, "the cheaper flight leaves six".split()) == 1 / 6        # one deletion
    assert _wer(ref, "the cheaper flight it leaves at six".split()) == 1 / 6  # one insertion
    assert _wer(ref, []) == 1
