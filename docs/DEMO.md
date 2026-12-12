# Demo guide (about 4 minutes)

## Before the demo
1. `scripts/dev-api.sh` and, in `apps/web`, `npm run build && npm run start`.
2. Open http://127.0.0.1:3000. The header badge should read **Demo mode — local templates & visuals**.
3. Authorized media: `assets/demo/soundseed-demo-track.wav` (synthesized by `scripts/make_demo_track.py`,
   no third-party rights) and `assets/demo/demo-lyrics.txt`. Use only music you have the rights to.
4. Fallback: run one campaign beforehand so a finished one is already on the dashboard. Label it as
   pre-generated if you show it instead of a live run.

## Script
1. **Landing** — "Turn one song into an entire campaign." → *Create campaign*.
2. **Create** — drop the demo track (plays locally), title "Neon Afterglow", artist, genre "synth pop",
   paste the lyrics, objective "Drive pre-saves", platforms TikTok + Reels, 4 videos → *Create*.
3. **Processing** — real job progress from the backend (analysis ≈ 2 s, rendering ≈ 25 s).
4. **Music intelligence** — waveform, 120 BPM, the two chorus excerpts with heuristic suitability scores
   and measured explanations; drag an excerpt edge and save to show manual adjustment.
5. **Creative strategy** — audience hypotheses (labeled as hypotheses), four concepts in four different
   formats with storyboards; edit a hook, then *Regenerate* one concept to get a different format.
6. **Video studio** — play the 9:16 videos (the audio is the selected excerpt), show caption/hashtags
   copy, evaluation panel with its disclaimer, "Local visuals · no generative AI" badge, *Download*.
   Re-render the edited concept (stale indicator → one click).
7. **Report** — diversity, measured processing time, "no external providers used", recommended testing
   order with reasoning and assumptions.
8. **Honesty close** — open the capabilities popover: what is local today, and what switches on with
   provider keys (LLM concepts, stock photos) behind consent and spend caps.

## If something fails
- Failed render: the card shows the error and *Retry*; other videos are unaffected.
- API unreachable banner: restart `scripts/dev-api.sh`; interrupted jobs appear as failed-retryable.
