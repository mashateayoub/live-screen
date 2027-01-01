# Changelog

Notable changes, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Voice understands French and 19 other European languages besides English, and works out
  which one it hears.
- Live text: your words on screen while you speak, after a one-time build.
- `bench/hearing.py` compares speech models on recordings of real people.

### Changed

- Speech is recognised with Parakeet v3 instead of Whisper `base.en`: fewer mistakes, and
  faster. It downloads 660 MB more and needs about 1 GB of memory. `LIVE_SCREEN_HEARING=base.en`
  or `--hearing base.en` brings the old one back; `LIVE_SCREEN_WHISPER` and `--whisper` still work.
- "Arrête", "annule" and "ça suffit" stop it too.

## [0.4.0] - 2026-12-28

First public release.

### Added

- Screen viewing with change versions, zoom and multiple monitors.
- Opt-in mouse and keyboard control, window and application tools, and named controls
  through the desktop's accessibility service.
- An on-screen badge, and a stop control triggered by your own mouse or keyboard.
- Hiding of private applications from images, window lists and input.
- `talk`: the agent speaks and listens inside your own session.
- `live-screen-talk`: a voice conversation about your screen, with speech handled locally and
  echo removal on speakers.
- A latency benchmark.

### Known limitations

- Linux with X11 only.
- Voice is English only. Words spoken over speaker playback are often misheard.
- Automatic tests on GitHub have not run yet; this release was tested locally.

[0.4.0]: https://github.com/mashateayoub/live-screen/releases/tag/v0.4.0
