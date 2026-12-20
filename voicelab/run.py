"""Chronos voice lab: render the same conversational lines with every candidate
engine and voice, measure them, and build an audition page to listen and pick.

    chronos.bat voicelab [engine ...]        (engines: kokoro piper pocket chatterbox)

Engines run in their own environments (voicelab/install_engines.ps1) so
experiments can't break Chronos. Results accumulate in state/voicelab/;
re-running one engine keeps the others. Opens state/voicelab/audition.html.
"""
import json
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chronos.speakable import speakable  # noqa: E402

OUT = ROOT / "state" / "voicelab"
AUDIO = OUT / "audio"
REFS = OUT / "refs"
HOME = Path(os.environ["USERPROFILE"]) / ".chronos"
LAB = HOME / "voicelab"

LINES = [
    "Morning. You've got a couple of things coming up today. Want me to run through them?",
    "Right. The design review's at 10:00, and lunch with Sam is at 12:30. After that you're clear until four.",
    "I've had a look. The cheaper flight leaves at 6:15, so you'd need to be up by 4:30. Honestly, I'd take the later one.",
    "Done. I've moved the PDF into Documents, under Invoices, and renamed it to match the others.",
    "That's not quite right, actually. The deadline's Friday the 23rd, not Thursday.",
    "Fair enough. Give me a second and I'll pull that up.",
]
REF_TEXT = ("The archive holds records from every season, and I keep them in order. "
            "Ask me anything you like, and I'll find it for you in a moment. "
            "It's quiet work, but somebody has to keep the time.")
REF_VOICES = ["bm_george", "bm_fable", "bm_lewis", "bf_emma"]

ENGINES = {
    "kokoro": {"python": HOME / "venv" / "Scripts" / "python.exe", "licence": "Apache 2.0",
               "about": "Current engine. 82M parameters, GPU. British presets and blends.",
               "voices": ["bm_george", "bm_lewis", "bm_daniel", "bm_fable", "bf_emma", "bf_isabella",
                          "bf_alice", "bf_lily", "bm_george,bm_fable", "bm_lewis,bm_daniel"]},
    "piper": {"python": LAB / "piper" / "Scripts" / "python.exe", "licence": "GPL-3.0 runtime; voices vary",
              "about": "Very light ONNX voices on the CPU.",
              "voices": ["en_GB-alan-medium", "en_GB-northern_english_male-medium", "en_GB-cori-high",
                         "en_GB-jenny_dioco-medium", "en_GB-alba-medium"]},
    "pocket": {"python": LAB / "pocket" / "Scripts" / "python.exe", "licence": "code MIT; weights: see huggingface.co/kyutai/pocket-tts (not verified here)",
               "about": "Kyutai Pocket TTS, 100M parameters on the CPU (leaves the GPU free). Built-in voices; "
                        "its voice-copying weights are gated behind a Hugging Face sign-in, so they're not used.",
               "voices": ["george", "charles", "paul", "michael", "peter_yearsley", "stuart_bell", "bill_boerst",
                          "caro_davy", "jane", "mary", "eve", "alba", "marius", "javert"]},
    "chatterbox": {"python": LAB / "chatterbox" / "Scripts" / "python.exe", "licence": "MIT",
                   "about": "Chatterbox Turbo, 350M, GPU. Expressive; takes its timbre from a reference clip "
                            "(here: synthetic British voices from Kokoro).",
                   "voices": [f"ref-{v}" for v in REF_VOICES]},
}


def make_refs():
    """Synthetic British reference clips for the engines that clone a timbre."""
    REFS.mkdir(parents=True, exist_ok=True)
    missing = [v for v in REF_VOICES if not (REFS / f"ref-{v}.wav").exists()]
    if not missing:
        return
    code = (
        "import sys, numpy as np; sys.path.insert(0, r'%s');"
        "from kokoro import KPipeline; from voicelab.engines.common import write_wav;"
        "p = KPipeline(lang_code='b', repo_id='hexgrad/Kokoro-82M')\n"
        "for v in %r:\n"
        "    a = np.concatenate([r.audio.cpu().numpy() for r in p(%r, voice=v, speed=1.0)])\n"
        "    write_wav(r'%s' + '/ref-' + v + '.wav', a, 24000)\n" % (ROOT, missing, REF_TEXT, REFS))
    subprocess.run([str(ENGINES["kokoro"]["python"]), "-c", code], check=True)


def run_engine(name, spec, lines):
    py = spec["python"]
    if not Path(py).exists():
        print(f"  {name}: not installed (voicelab/install_engines.ps1 {name})")
        return None
    job = {"out": str(AUDIO), "lines": lines, "voices": spec["voices"], "ref_dir": str(REFS),
           "cache": str(LAB / "cache"), "speed": 1.15}
    job_file = OUT / f"job-{name}.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    runner = ROOT / "voicelab" / "engines" / f"{name}_engine.py"
    print(f"  {name}: rendering {len(spec['voices'])} voices x {len(lines)} lines...", flush=True)
    p = subprocess.run([str(py), str(runner), str(job_file)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=str(ROOT))
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT ")), None)
    if not line:
        err = (p.stderr or p.stdout).strip().splitlines()[-3:]
        print(f"  {name}: FAILED: {' | '.join(err)}")
        return [{"engine": name, "voice": "-", "error": " | ".join(err)[:400]}]
    res = json.loads(line[7:])
    for r in res:
        print(f"    {r['voice']:<34} " + (r.get("error") or
              f"first audio {r['first_audio_s']}s, {r['realtime_x']}x real time, GPU {r['gpu_mb']} MB"))
    return res


def _words(text):
    import re
    t = speakable(text).lower().replace("-", " ")
    return re.sub(r"[^a-z0-9' ]+", " ", t).split()


def _wer(ref, hyp):
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[-1] / max(len(ref), 1)


def score(results, lines):
    """Intelligibility: Whisper transcribes every clip; word accuracy against the
    intended text. Measures clarity and pronunciation, not naturalness."""
    from chronos.ears import _add_cuda_dll_dirs
    _add_cuda_dll_dirs()                     # cuBLAS/cuDNN come from torch/lib, as in Chronos
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel("small.en", device="cuda", compute_type="float16")
    except Exception:
        model = WhisperModel("small.en", device="cpu", compute_type="int8")
    refs = [_words(l) for l in lines]
    for r in results:
        if r.get("error") or "accuracy" in r:
            continue
        errs = []
        for ref, f in zip(refs, r["files"]):
            segs, _ = model.transcribe(str(AUDIO / f), language="en", beam_size=5)
            errs.append(_wer(ref, _words(" ".join(s.text for s in segs))))
        r["accuracy"] = round(100 * (1 - sum(errs) / len(errs)), 1)
        print(f"    {r['engine']:<11} {r['voice']:<34} word accuracy {r['accuracy']}%")


def build_page(results, lines):
    def esc(s):
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    cards = []
    for name, spec in ENGINES.items():
        rows = [r for r in results if r["engine"] == name]
        if not rows:
            continue
        voices = []
        for r in rows:
            if r.get("error"):
                voices.append(f'<div class="voice err"><h3>{esc(r["voice"])}</h3><p>{esc(r["error"])}</p></div>')
                continue
            players = "".join(
                f'<div class="line"><span>{i}</span><audio controls preload="none" src="audio/{f}"></audio></div>'
                for i, f in enumerate(r["files"], 1))
            voices.append(
                f'<div class="voice"><h3>{esc(r["voice"])}</h3>'
                f'<p class="m">first audio <b>{r["first_audio_s"]} s</b> · <b>{r["realtime_x"]}×</b> real time'
                f' · GPU <b>{r["gpu_mb"]} MB</b> · load {r["load_s"]} s'
                + (f' · heard right <b>{r["accuracy"]}%</b>' if "accuracy" in r else "")
                + f'</p>{players}</div>')
        cards.append(f'<section><h2>{esc(name)} <small>{esc(spec["licence"])}</small></h2>'
                     f'<p class="about">{esc(spec["about"])}</p><div class="grid">{"".join(voices)}</div></section>')
    script = "".join(f"<li>{esc(l)}</li>" for l in lines)
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Chronos voice lab</title>
<style>
:root{{--bg:#0a0c10;--panel:#11151c;--ink:#e6e8ec;--muted:#8a93a3;--line:#1f2632;--accent:#5ac8e6}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:32px 20px 64px}} h1{{font-weight:600;letter-spacing:.02em;margin:0 0 4px}}
h2{{margin:40px 0 4px;font-weight:600}} h2 small{{color:var(--muted);font-weight:400;font-size:13px;margin-left:8px}}
.about,.lead{{color:var(--muted);margin:0 0 14px}} ol{{color:var(--muted);padding-left:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px}}
.voice{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}}
.voice h3{{margin:0 0 2px;font-size:15px;color:var(--accent)}} .m{{margin:0 0 10px;color:var(--muted);font-size:12.5px}}
.m b{{color:var(--ink);font-weight:500}} .line{{display:flex;align-items:center;gap:8px;margin:4px 0}}
.line span{{width:16px;color:var(--muted);font-size:12px}} audio{{width:100%;height:30px}} .err p{{color:#e0867a;font-size:13px}}
</style></head><body><main>
<h1>Chronos voice lab</h1><p class="lead">Same six lines, every candidate voice. Listen with the headphones or
speakers you'll use with Chronos, then tell Chronos (or me) which engine and voice to use. Measured on this PC,
each line fed one sentence at a time the way Chronos speaks: <b>first audio</b> is how long until the first sentence
can start playing; <b>real time</b> is how many times faster than speech it renders (above 1 keeps up);
<b>heard right</b> is the share of words speech recognition transcribed exactly as intended (clarity and
pronunciation, not naturalness).</p>
<ol>{script}</ol>{''.join(cards)}</main></body></html>"""
    (OUT / "audition.html").write_text(html, encoding="utf-8")


def main():
    wanted = [a for a in sys.argv[1:] if not a.startswith("-")] or list(ENGINES)
    if "--score-only" in sys.argv:          # re-score and rebuild the page, render nothing
        wanted = []
    AUDIO.mkdir(parents=True, exist_ok=True)
    lines = [speakable(l) for l in LINES]
    make_refs()
    store = OUT / "results.json"
    results = json.loads(store.read_text(encoding="utf-8")) if store.exists() else []
    for name in wanted:
        res = run_engine(name, ENGINES[name], lines)
        if res is not None:
            results = [r for r in results if r["engine"] != name] + res
            store.write_text(json.dumps(results, indent=1), encoding="utf-8")
    if "--no-score" not in sys.argv:
        print("  scoring intelligibility (Whisper transcribes every clip)...", flush=True)
        score(results, lines)
        store.write_text(json.dumps(results, indent=1), encoding="utf-8")
    build_page(results, LINES)
    page = OUT / "audition.html"
    print(f"audition page: {page}")
    if "--no-open" not in sys.argv:
        webbrowser.open(page.as_uri())


if __name__ == "__main__":
    main()
