# Chronos transformation: plan and status

The working plan for turning Chronos from a voice assistant into a personal AI
environment. Kept short and current: each phase is ticked off as it lands, with
what was verified. Started 2026-12-20 from commit `9cc34bb` (tag
`pre-transformation`).

## Phase 1: audit (done 2026-12-20)

Baseline: 43 tests pass; doctor passes (Claude signed in); ~3,400 lines
(`chronos/` engine, `face/index.html`, `scripts/`). GPU idle use 1.2 of 8 GB.

What works and stays:
- Brain: one warm Claude Code session (Claude Agent SDK), streaming sentences,
  interrupt and re-align, spoken permission gate in code (`gate.py`).
- Voice I/O: faster-whisper on GPU (0.15-0.21 s per utterance), Kokoro on GPU
  (~80 ms to first audio), WASAPI out (25 ms), push-to-talk / wake / open mic.
- Face: canvas astrolabe, local server with per-launch token, captions, cards.
- Memory: markdown vault + CLAUDE.md identity; reminders (JSON + MCP tools).

Limits found:
- Voice quality: one engine (Kokoro, bm_george); flat prosody; no text
  normalization for times/dates/units; long answers are read out in full.
- App: a browser window opened by a Python script; no tray, no autostart, no
  companion mode, no history/memory/settings UI; a crash leaves nothing running.
- Intelligence: memory retrieval is whatever Glob/Grep the model chooses; no
  index, no conversation summaries; permission gate is ask/auto only (no tiers).
- Computer: no screen understanding, no Windows/UI automation beyond shell.
- Cost: Claude turns use the Pro plan (5-hour and weekly limits); everything
  else is local and free.

## Phase 2: architecture

Keep the Claude Agent SDK brain and the engine; grow around it in modules.

```
 chronos-app (desktop shell: tray, companion, full app; restarts the engine)
      |  HTTP on localhost (token)
 chronos engine (voice, brain, tools, reminders, automations)
      |                         \
 Claude Code (Agent SDK)        local models: Whisper, TTS (pluggable), later OCR
      |
 MCP tools: chronos (time, reminders, screen cards) + memory + windows + workflows
```

Decisions:
- **Voice**: pluggable TTS engines behind one interface; choose by benchmark
  plus your ears (voice lab with audition page). Local and free only.
- **Desktop app**: pywebview (Edge WebView2, already on Windows 11) + pystray.
  Reuses the existing HTML/canvas face as one design system; light (no Qt
  WebEngine). The engine stays a separate process so the GPU work never
  blocks the UI and the shell can restart it after a crash.
- **Packaging**: a real install (venv + Start menu/Desktop shortcuts +
  optional autostart + uninstall), not a frozen exe: PyTorch with CUDA does not
  freeze reliably and would be several GB per update.
- **Memory**: keep the vault as the source of truth; add a rebuildable SQLite
  index (full-text, later embeddings) exposed as a `memory_search` tool;
  conversation summaries written to the vault.
- **Permissions**: risk tiers (read: auto; low: auto + logged; medium:
  configurable; high: always ask) with an activity log.
- **Computer**: Windows tools (apps, windows, files, screenshot-on-request with
  a visible indicator, UI automation) as MCP tools under the same gate.

## Phases

- [ ] 3. Voice: lab + benchmarks + audition page; text normalizer; spoken
      summary with on-screen detail; integrate the chosen engine.
- [ ] 4. Desktop app: companion window, full app (chat history, reminders,
      memory browser, settings, voice picker, health, activity), tray,
      autostart, engine supervision, installer.
- [ ] 5. Intelligence: memory index + search tool, conversation summaries,
      risk-tiered permissions, activity log.
- [ ] 6. Computer: Windows app/window/file tools, on-request screen
      understanding, browser workflows.
- [ ] 7. Automation and proactive help: workflows (time and file triggers),
      morning briefing, follow-ups.

## Status log

- 2026-12-20: Phase 1 done; plan written; tag `pre-transformation`.
- 2026-12-20: Phase 3 in progress.
  - Done: `chronos/speakable.py` (times/dates/money/units/abbreviations to
    spoken form, 22 tests); conversational answer shapes in
    `config.VOICE_DISCIPLINE`; voice lab (`voicelab/`, `chronos.bat
    voicelab`) with Kokoro measured: 10 British voices/blends, 0.12-0.14 s
    to first audio, 33-40x real time, 707 MB GPU.
  - Running: `voicelab/install_engines.ps1` (Piper, Pocket TTS, Chatterbox
    Turbo into `%USERPROFILE%\.chronos\voicelab\<engine>`); then
    `python voicelab/run.py piper pocket chatterbox` to render and measure
    them and rebuild `state/voicelab/audition.html`.
  - Next: the user listens and picks; then a pluggable engine interface in
    `chronos/mouth.py` (`KokoroEngine` is one engine) runs the chosen engine
    (out-of-process for engines with a different torch, e.g. Chatterbox).
  - Then Phase 4 (desktop app: pywebview + pystray shell).
- Note: a one-shot resume is scheduled in the Claude session for 03:43 local
  on 2026-12-20 (after the 5-hour usage limit resets).
