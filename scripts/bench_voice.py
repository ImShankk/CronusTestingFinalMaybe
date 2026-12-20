"""Measure the local voice pipeline, so changes are judged by numbers.

    python scripts/bench_voice.py [label] [--brain]

Measures, on this machine's real devices (nothing is played out loud):
  mic_release_s     talk key released -> recording handed over (tail + mic close)
  stt_s             transcribing a ~3.5 s spoken question (Whisper)
  first_audio_s     text handed to the mouth -> first audio block reaches the
                    sound card (rendering + queues + playback loop), first clause
  device_latency_s  the output stream's own buffering
  speech_wpm        speaking rate of a standard five-sentence reply
  silence_s         total silence inside that reply (pauses >= 100 ms)
  reply_s           how long that reply takes to say
With --brain (uses your Claude plan): time to first words from Claude, 3 turns.

Results print as a table and are saved to state/bench-<label>.json.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chronos.config import STATE_DIR, load  # noqa: E402
from chronos.quiet import hush  # noqa: E402

CFG = load()
hush(CFG)

import numpy as np  # noqa: E402

from chronos.bus import Bus  # noqa: E402
from chronos.mouth import RATE, Mouth  # noqa: E402

REPLY = ("Sure, here's where tomorrow stands. You've got the design review at ten, "
         "and lunch with Sam at noon. After that the afternoon is clear, so it's a good window "
         "for the report. I'd start it before three, while it's quiet. Want me to set a reminder?")
OPENER = "Sure, here's where tomorrow stands."
QUESTION = "Hey Chronos, what's on my calendar for tomorrow afternoon?"


class SilentMouth(Mouth):
    """The real mouth and the real output stream, writing silence instead of
    speech, and timing when each utterance's first block reaches the device."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.first_block_at: float | None = None

    def _write(self, block):
        if self.speaking and self.first_block_at is None and np.any(block):
            self.first_block_at = time.perf_counter()
        super()._write(np.zeros_like(block))


def median(xs):
    return round(statistics.median(xs), 3)


def bench_tts(results):
    bus = Bus()
    m = SilentMouth(dict(CFG, thinking_tick=False), bus)
    m.warm()
    m.say("Warming up the output stream.")
    m.wait_done(30)
    time.sleep(0.5)
    firsts = []
    for _ in range(5):
        m.first_block_at = None
        t = time.perf_counter()
        m.say(OPENER)
        while m.first_block_at is None and time.perf_counter() - t < 10:
            time.sleep(0.001)
        firsts.append(m.first_block_at - t)
        m.wait_done(30)
        time.sleep(0.3)
    results["first_audio_s"] = median(firsts)
    try:
        results["device_latency_s"] = round(float(m._stream.latency), 3) if m._stream else None
    except Exception:
        results["device_latency_s"] = None

    audio = np.concatenate(list(m.engine.synth(REPLY)))
    dur = audio.size / RATE
    words = len(REPLY.split())
    win = int(0.01 * RATE)
    frames = audio[: audio.size // win * win].reshape(-1, win)
    quiet = np.abs(frames).max(axis=1) < 0.004
    silence, run = 0.0, 0
    for q in list(quiet) + [False]:
        if q:
            run += 1
        else:
            if run * 0.01 >= 0.1:
                silence += run * 0.01
            run = 0
    results["reply_s"] = round(dur, 2)
    results["speech_wpm"] = round(words / dur * 60)
    results["silence_s"] = round(silence, 2)
    results["tts_device"] = getattr(m.engine, "device", "?")
    m.shutdown()
    return audio


def bench_stt(results):
    from chronos.ears import Ears
    from chronos.mouth import KokoroEngine
    e = Ears(CFG)
    e.warm()
    k = KokoroEngine(CFG.get("voice"), 1.0, CFG.get("tts_device", "auto"))
    a24 = np.concatenate(list(k.synth(QUESTION)))
    x = np.linspace(0, a24.size - 1, int(a24.size * 16000 / RATE))
    a16 = np.interp(x, np.arange(a24.size), a24).astype(np.float32)
    times, text = [], ""
    for _ in range(5):
        t = time.perf_counter()
        text = e.transcribe(a16)
        times.append(time.perf_counter() - t)
    results["stt_s"] = median(times)
    results["stt_audio_s"] = round(a16.size / 16000, 2)
    results["stt_text"] = text
    results["stt_device"] = e.device_desc

    releases = []
    for _ in range(3):
        held_until = time.perf_counter() + 0.8
        released = {}

        def is_held():
            if time.perf_counter() < held_until:
                return True
            released.setdefault("t", time.perf_counter())
            return False
        e.record_held(is_held, min_s=0.1)
        releases.append(time.perf_counter() - released["t"])
    results["mic_release_s"] = median(releases)


def bench_brain(results):
    import asyncio

    from claude_agent_sdk import ClaudeSDKClient

    from chronos import clock
    from chronos.brain import Brain

    async def run():
        b = Brain(CFG)
        client = ClaudeSDKClient(options=b._options(None))
        await client.connect()
        tz = clock.zone(CFG.get("timezone"))
        out = []
        for q in ("Hey, how's it going?", "Give me one quick tip for focus.", "Why does that work?"):
            t = time.perf_counter()
            await client.query(f"{clock.stamp(clock.now(tz))} {q}")
            first = None
            async for msg in client.receive_response():
                if type(msg).__name__ == "StreamEvent" and first is None:
                    ev = msg.event or {}
                    if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                        first = time.perf_counter() - t
                if type(msg).__name__ == "ResultMessage":
                    break
            out.append(first or 0)
        await client.disconnect()
        return out
    firsts = asyncio.run(run())
    results["brain_first_words_s"] = [round(x, 2) for x in firsts]
    results["brain_warm_median_s"] = median(firsts[1:])


def main():
    label = next((a for a in sys.argv[1:] if not a.startswith("--")), "run")
    results = {"label": label, "voice": CFG.get("voice"), "speed": CFG.get("speed")}
    bench_tts(results)
    bench_stt(results)
    if "--brain" in sys.argv:
        bench_brain(results)
    local = results["mic_release_s"] + results["stt_s"] + results["first_audio_s"] + (results["device_latency_s"] or 0)
    results["local_overhead_s"] = round(local, 3)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / f"bench-{label}.json").write_text(json.dumps(results, indent=2))
    w = max(len(k) for k in results)
    for k, v in results.items():
        print(f"  {k:<{w}}  {v}")


if __name__ == "__main__":
    main()
