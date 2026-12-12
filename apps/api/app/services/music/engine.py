"""LocalMusicEngine: implements ``soundseed_contracts.engines.MusicEngine`` on-device."""
from __future__ import annotations

from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
from soundseed_contracts.engines import EngineError, EngineSettings, ProgressCallback
from soundseed_contracts.enums import Capability, ProviderMode, SegmentType
from soundseed_contracts.models import (
    MAX_SEGMENT_S,
    MIN_SEGMENT_S,
    CampaignBrief,
    MusicAnalysisResult,
    NormalizedTrack,
    ProviderCapability,
    SegmentCandidate,
    TrackInfo,
)

from . import analysis, diversity, media, segments
from .lyrics import analyze_lyrics

ANALYSIS_VERSION = f"soundseed-music/1.3 librosa-{librosa.__version__}"


def _noop(_: float, __: str) -> None:
    return None


def _r(arr: np.ndarray, nd: int = 3) -> list[float]:
    return [round(float(x), nd) for x in arr]


class LocalMusicEngine:
    def __init__(self, settings: EngineSettings):
        self.settings = settings

    # ---------------------------------------------------------------- normalize
    def normalize(self, src: Path, dst_dir: Path) -> NormalizedTrack:
        return media.normalize(src, dst_dir, self.settings)

    # ---------------------------------------------------------------- analyze
    def analyze(self, audio_path: Path, brief: CampaignBrief, progress: ProgressCallback | None = None) -> MusicAnalysisResult:
        report = progress or _noop
        report(0.0, "Inspecting audio")
        path = Path(audio_path).resolve()
        # Only the canonical WAV written by normalize() is ever decoded here (F-017):
        # ffprobe restricted to the wav demuxer, then soundfile (no audioread fallback).
        probe = media.probe_audio(path, self.settings, formats=media.CANONICAL_FORMATS)
        max_s = float(self.settings.max_audio_duration_s)
        if probe.duration_s > max_s:  # reject before anything is decoded
            raise EngineError("audio_too_long", f"The audio is longer than the {int(max_s)} s limit.")
        report(0.05, "Loading audio")
        try:
            info = sf.info(str(path))
            if info.format != "WAV" or not info.subtype.startswith("PCM"):
                raise ValueError("not canonical PCM WAV")
            frames = min(int(info.frames), int(max_s * info.samplerate))
            data, file_sr = sf.read(str(path), frames=frames, dtype="float32", always_2d=True)
            y = librosa.resample(data.mean(axis=1), orig_sr=file_sr, target_sr=analysis.SR, res_type="soxr_hq")
            del data
        except Exception:  # noqa: BLE001 - decoder errors are varied; never leak paths
            raise EngineError("unsupported_media", "The audio could not be decoded for analysis.", detail="canonical WAV read failed") from None
        y = np.nan_to_num(np.asarray(y, dtype=np.float32))
        duration = len(y) / analysis.SR
        if duration < MIN_SEGMENT_S:
            raise EngineError("unsupported_media", f"The audio is shorter than {MIN_SEGMENT_S:.0f} s.")

        feats = analysis.extract(y, duration, report)
        del y
        warnings = list(feats.warnings)
        if duration < 8.0:
            warnings.append("Very short track: structure and tempo estimates are unreliable.")

        report(0.72, "Reading lyrics" if brief.lyrics else "Selecting excerpts")
        lyrics = analyze_lyrics(brief.lyrics) if brief.lyrics else None

        # Score from exactly the values that will be stored, so score_segment() reproduces them.
        feats.beats = np.round(feats.beats, 3)
        feats.energy = np.round(feats.energy, 4)
        feats.energy_hop_s = round(feats.energy_hop_s, 6)
        vocal_curve = np.round(np.clip(np.asarray(feats.vocal, dtype=float), 0.0, 1.0), 3)[: len(feats.energy)]
        ctx = segments.Context(
            duration=duration, bpm=feats.bpm, bpm_confidence=feats.bpm_confidence, beats=feats.beats,
            energy=feats.energy, energy_hop_s=feats.energy_hop_s, sections=feats.sections,
            chorus=feats.chorus, transitions=feats.transitions, lyrics=lyrics, vocal=vocal_curve,
            units=(diversity.UnitFeatures(feats.unit_times, feats.unit_groups)
                   if feats.unit_groups is not None and feats.unit_times is not None else None),
        )
        report(0.85, "Selecting excerpts")
        segs = segments.propose(
            ctx, warnings, diversity_weight=self.settings.segment_diversity_weight,
            min_relevance_ratio=self.settings.segment_min_relevance_ratio,
        )
        if not segs:
            raise EngineError("unsupported_media", "No usable excerpt could be found in this audio.")

        track = TrackInfo(
            duration_s=round(duration, 3), sample_rate=probe.sample_rate, channels=probe.channels,
            codec=probe.codec, container=probe.container,
        )
        dedup: list[str] = []
        for w in warnings:
            if w not in dedup:
                dedup.append(w[:500])
        result = MusicAnalysisResult(
            analysis_version=ANALYSIS_VERSION,
            track=track,
            bpm=feats.bpm,
            bpm_confidence=feats.bpm_confidence,
            beats=_r(feats.beats),
            onsets=_r(feats.onsets),
            energy_hop_s=round(feats.energy_hop_s, 6),
            energy=_r(feats.energy, 4),
            waveform_peaks=_r(feats.peaks, 4),
            sections=feats.sections,
            chorus_candidates=feats.chorus,
            transitions=feats.transitions,
            moods=feats.moods,
            energy_level=feats.energy_level,
            vocal_activity=[float(v) for v in vocal_curve],
            arousal=feats.arousal,
            valence=feats.valence,
            lyrics=lyrics,
            segments=segs,
            warnings=dedup[:20],
        )
        report(1.0, "Analysis complete")
        return result

    # ---------------------------------------------------------------- score_segment
    def score_segment(self, analysis_result: MusicAnalysisResult, start_s: float, end_s: float) -> SegmentCandidate:
        dur = analysis_result.track.duration_s
        a = min(max(0.0, float(start_s)), dur)
        b = min(max(0.0, float(end_s)), dur)
        if not (MIN_SEGMENT_S <= b - a <= MAX_SEGMENT_S):
            raise EngineError(
                "invalid_segment",
                f"Excerpts must be {MIN_SEGMENT_S:.0f}-{MAX_SEGMENT_S:.0f} s long within the track.",
            )
        ctx = segments.Context.from_analysis(analysis_result)
        kind = SegmentType.CUSTOM
        for s in analysis_result.segments:  # matches a detected excerpt → keep its type
            inter = segments._overlap(a, b, s.start_s, s.end_s)
            union = max(b, s.end_s) - min(a, s.start_s)
            if union > 0 and inter / union >= 0.8:
                kind = s.segment_type
                break
        return segments.make_candidate(ctx, a, b, kind)

    # ---------------------------------------------------------------- capabilities
    def capabilities(self) -> list[ProviderCapability]:
        return [
            ProviderCapability(
                capability=Capability.TRANSCRIPTION, provider="none", mode=ProviderMode.DISABLED,
                available=False, paid=False,
                reason="Lyrics transcription is not implemented; paste lyrics manually to use lyric heuristics.",
            )
        ]
