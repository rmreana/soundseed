# Demo media

- `soundseed-demo-track.wav` — an original ~76 s instrumental (120 BPM, A minor / C major) **synthesized
  entirely by `scripts/make_demo_track.py`** from numpy oscillators and seeded noise. It contains no
  samples, recordings or third-party material and is free of third-party rights. Regenerate it with:

  ```
  .venv/bin/python scripts/make_demo_track.py
  ```

  Structure (one bar = 2 s): intro 0–8 s · verse 8–24 s · chorus 24–40 s · verse 40–52 s ·
  chorus 52–68 s · outro 68–76 s. The chorus is louder (four-on-the-floor kick, hats, lead hook) and
  repeats identically. Format: mono, 22.05 kHz, 16-bit PCM WAV. Output is deterministic.

- `demo-lyrics.txt` — original placeholder lyric lines written for this project (not from any existing
  song), for exercising the lyrics heuristics. They are not sung in the demo track.
