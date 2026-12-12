"""Helpers for video-engine tests: synthesized audio, concepts, requests (no network)."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from soundseed_contracts.enums import GenerationMode, Motion, Platform, TransitionIn
from soundseed_contracts.models import (
    CreativeConcept,
    RenderRequest,
    StoryboardScene,
    new_id,
)

SR = 44100
BLOCK_S = 5.0
FREQS = [220.0, 330.0, 440.0, 550.0, 660.0, 770.0, 880.0, 990.0]  # one sine per 5 s block

requires_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                     reason="ffmpeg/ffprobe not installed")


def make_time_coded_wav(path: Path, duration_s: float = 40.0) -> Path:
    """Stereo WAV where each 5 s block is a distinct sine frequency (identifies time)."""
    t = np.arange(int(duration_s * SR)) / SR
    freqs = np.array(FREQS)[np.minimum((t // BLOCK_S).astype(int), len(FREQS) - 1)]
    phase = 2 * np.pi * np.cumsum(freqs) / SR
    mono = 0.4 * np.sin(phase).astype(np.float32)
    sf.write(str(path), np.stack([mono, mono], axis=1), SR, subtype="PCM_16")
    return path


def make_concept(n_scenes: int = 4, total: float = 15.0, texts: list[str | None] | None = None,
                 asset_ids: list[str | None] | None = None) -> CreativeConcept:
    edges = np.linspace(0, total, n_scenes + 1)
    motions = list(Motion)
    trans = [TransitionIn.FADE, TransitionIn.CROSSFADE, TransitionIn.CUT, TransitionIn.CROSSFADE]
    scenes = []
    for i in range(n_scenes):
        scenes.append(StoryboardScene(
            index=i, start_s=float(edges[i]), end_s=float(edges[i + 1]),
            description=f"Scene {i + 1}",
            visual_prompt=["neon city night lights", "soft dreamy clouds", "bright summer beach", "dark moody rain"][i % 4],
            on_screen_text=(texts[i] if texts and i < len(texts) else f"Line {i + 1} of the hook"),
            motion=motions[(i + 1) % len(motions)],
            transition_in=trans[i % len(trans)],
            asset_id=(asset_ids[i] if asset_ids and i < len(asset_ids) else None),
        ))
    return CreativeConcept(
        title="Test concept", format_id="lyric-visualizer", audience_id=new_id(), segment_id=new_id(),
        objective="Test objective", opening_hook="Wait for the drop", justification="Because tests.",
        visual_direction="Neon night energy", palette=["#1b1035", "#ff3d7f", "#ffd166", "#06d6a0"],
        scenes=scenes, caption="Caption", hashtags=["#test"], recommended_platform=Platform.TIKTOK,
        asset_requirements=[], generation_mode=GenerationMode.DEMO_TEMPLATE, provider="demo-templates",
    )


def make_request(song: Path, out: Path, *, start: float = 10.0, quality: str = "preview", **kw) -> RenderRequest:
    concept = kw.pop("concept", None) or make_concept()
    total = concept.total_duration_s
    return RenderRequest(
        concept=concept, segment_start_s=start, segment_end_s=start + total, audio_path=song,
        beats=[start + 0.5 * i for i in range(int(total * 2))], song_title="Test Song", artist_name="Test Artist",
        output_dir=out, quality=quality, **kw,
    )
