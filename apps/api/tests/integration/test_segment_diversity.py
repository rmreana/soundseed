"""QA round 3 (qa-3): independent verification of diversity-aware excerpt selection.

Everything is measured with code in THIS file, not the implementer's helpers:

* Test tracks are synthesized here from numpy oscillators. Each track comes with its own ground-truth
  section map, so "distinct sections covered" is counted against what was actually synthesized, not
  against the engine's own segmentation.
* Acoustic similarity is measured here (``independent_similarity``): z-scored MFCC means (timbre) and
  mean chroma (harmony), each compared by cosine similarity and averaged into [0, 1]. The engine's
  similarity function is never used.
* The real music engine runs through the backend settings (``build_engine_settings``) as it does in the
  app: normalize -> analyze.

Run ``python apps/api/tests/integration/test_segment_diversity.py`` (with PYTHONPATH set) to print the
before/after comparison table used in ``docs/agent-reports/qa-3-round3.md``.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import librosa
import numpy as np
import pytest
import soundfile as sf
from pydantic import ValidationError
from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.models import (
    MAX_SEGMENT_S,
    MIN_SEGMENT_S,
    CampaignBrief,
    MusicAnalysisResult,
)

SR = 22050
REPO = Path(__file__).resolve().parents[4]
DEMO_TRACK = REPO / "assets" / "demo" / "soundseed-demo-track.wav"
# Ground truth of the demo track, from scripts/make_demo_track.py (bar = 2 s).
DEMO_SECTIONS = [("intro", 0, 8), ("verse", 8, 24), ("chorus", 24, 40), ("verse", 40, 52),
                 ("chorus", 52, 68), ("outro", 68, 76)]
MAX_OVERLAP = 0.25


# =============================================================================== synthesis (QA-owned)
def _hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    return np.clip(t / max(attack, 1e-4), 0, 1) * np.exp(-t / max(decay, 1e-4))


def _osc(freq: float, dur: float, kind: str, decay: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    if kind == "saw":
        sig = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 10))
    elif kind == "square":
        sig = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 11, 2))
    elif kind == "fm":
        sig = np.sin(2 * np.pi * freq * t + 2.5 * np.sin(2 * np.pi * freq * 3.5 * t))
    elif kind == "tri":
        sig = sum(((-1) ** ((k - 1) // 2)) * np.sin(2 * np.pi * freq * k * t) / k**2 for k in range(1, 12, 2))
    else:
        sig = np.sin(2 * np.pi * freq * t)
    rel = np.clip((dur - t) / 0.02, 0, 1)
    return sig * _env(n, 0.005, decay) * rel


@dataclass(frozen=True)
class Part:
    """One synthesized section. ``drums``: none | half | four | break | busy."""

    label: str
    bars: int
    chords: tuple[tuple[int, ...], ...]
    pad: str = "sine"
    drums: str = "half"
    lead: tuple[tuple[float, float, int], ...] = ()
    lead_kind: str = "square"
    gain: float = 1.0
    noise_bed: float = 0.0


def synth(parts: list[Part], bpm: float = 120.0, seed: int = 7) -> tuple[np.ndarray, list[tuple[str, float, float]]]:
    """Render ``parts`` and return (audio, ground-truth [(label, start_s, end_s)])."""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    bar = 4 * beat
    total = sum(p.bars for p in parts) * bar
    buf = np.zeros(int(total * SR) + SR)
    nk = int(0.25 * SR)
    tk = np.arange(nk) / SR
    kick = np.sin(2 * np.pi * np.cumsum(50 + 90 * np.exp(-tk * 30)) / SR) * _env(nk, 0.002, 0.09)
    ns = int(0.2 * SR)
    snare = 0.6 * rng.standard_normal(ns) * _env(ns, 0.001, 0.05)
    nh = int(0.05 * SR)
    hat = np.diff(rng.standard_normal(nh), prepend=0.0) * _env(nh, 0.0005, 0.01)

    def add(t0: float, sig: np.ndarray, g: float) -> None:
        i = round(t0 * SR)
        j = min(len(buf), i + len(sig))
        if i < j:
            buf[i:j] += g * sig[: j - i]

    truth: list[tuple[str, float, float]] = []
    t_sec = 0.0
    for p in parts:
        truth.append((p.label, round(t_sec, 3), round(t_sec + p.bars * bar, 3)))
        for b in range(p.bars):
            tb = t_sec + b * bar
            chord = p.chords[b % len(p.chords)]
            for m in chord:
                add(tb, _osc(_hz(m), bar, p.pad, 1.2 if p.pad != "sine" else 3.0), 0.06 * p.gain)
            add(tb, _osc(_hz(chord[0] - 24), bar, "sine", 0.6), 0.2 * p.gain)
            for q in range(4):
                tq = tb + q * beat
                if p.drums in ("half", "four", "busy") and (q in (0, 2) or p.drums != "half"):
                    add(tq, kick, 0.8 * p.gain)
                if p.drums in ("half", "four", "busy") and q in (1, 3):
                    add(tq, snare, 0.4 * p.gain)
                if p.drums in ("four", "busy"):
                    for h in ((0.0, 0.5) if p.drums == "four" else (0.0, 0.25, 0.5, 0.75)):
                        add(tq + h * beat, hat, 0.25 * p.gain)
                if p.drums == "break" and q == 0 and b % 2 == 0:
                    add(tq, kick, 0.5 * p.gain)
            if p.lead and b % 2 == 0:
                for off, ln, m in p.lead:
                    add(tb + off * beat, _osc(_hz(m), ln * beat, p.lead_kind, 0.6), 0.1 * p.gain)
            if p.noise_bed:
                add(tb, rng.standard_normal(int(bar * SR)) * 0.5, p.noise_bed * p.gain)
        t_sec += p.bars * bar
    y = buf[: int(total * SR)]
    y = y / (np.max(np.abs(y)) + 1e-9) * 0.85
    return y.astype(np.float32), truth


AM = ((57, 60, 64), (62, 65, 69), (57, 60, 64), (56, 59, 64))
FGC = ((53, 57, 60), (55, 59, 62), (48, 52, 55), (48, 52, 55))
BRIDGE = ((61, 64, 68), (66, 69, 73), (59, 63, 66), (64, 68, 71))  # C#m F#m B E: far from both
DROP = ((50, 53, 57), (50, 53, 57), (46, 50, 53), (48, 52, 55))
HOOK = ((0, 1, 72), (1, 0.5, 74), (1.5, 0.5, 76), (2, 1.5, 79), (4, 1, 77), (5, 1, 76), (6, 2, 72))
BRIDGE_LEAD = ((0, 2, 80), (2, 2, 78), (4, 4, 75))


def track_vcb() -> tuple[np.ndarray, list]:
    """Pop form with contrast: intro, verse, chorus, verse, chorus, bridge, drop, chorus, outro (128 s)."""
    verse = Part("verse", 8, AM, pad="sine", drums="half")
    chorus = Part("chorus", 8, FGC, pad="saw", drums="four", lead=HOOK, gain=1.3)
    return synth([
        Part("intro", 4, AM, pad="sine", drums="none", gain=0.5),
        verse, chorus, verse, chorus,
        Part("bridge", 8, BRIDGE, pad="tri", drums="break", lead=BRIDGE_LEAD, lead_kind="fm", gain=0.8),
        Part("drop", 8, DROP, pad="square", drums="busy", gain=1.4, noise_bed=0.05),
        chorus,
        Part("outro", 4, AM, pad="sine", drums="none", gain=0.4),
    ], seed=11)


def track_through() -> tuple[np.ndarray, list]:
    """Through-composed: six different sections, nothing repeats (72 s)."""
    keys = [AM, FGC, BRIDGE, DROP, ((52, 55, 59), (57, 60, 64)), ((63, 67, 70), (58, 62, 65))]
    pads = ["sine", "saw", "tri", "square", "fm", "saw"]
    drums = ["none", "half", "break", "four", "busy", "half"]
    leads = [(), HOOK, BRIDGE_LEAD, (), ((0, 1, 84), (1, 1, 83), (2, 2, 79)), HOOK]
    parts = [Part(f"part{i + 1}", 6, keys[i], pad=pads[i], drums=drums[i], lead=leads[i],
                  lead_kind="tri" if i % 2 else "square", gain=0.6 + 0.15 * i) for i in range(6)]
    return synth(parts, seed=12)


def track_loop() -> tuple[np.ndarray, list]:
    """One 4-bar loop repeated for 64 s: nothing to contrast."""
    return synth([Part("loop", 32, FGC, pad="saw", drums="four", lead=HOOK)], seed=13)


def track_short(seconds: float) -> tuple[np.ndarray, list]:
    """Short track: verse then chorus, cut to ``seconds``."""
    y, truth = synth([Part("verse", 8, AM, drums="half"), Part("chorus", 8, FGC, pad="saw", drums="four",
                                                              lead=HOOK, gain=1.3)], seed=14)
    n = int(seconds * SR)
    y = y[:n].copy()
    y[-int(0.05 * SR):] *= np.linspace(1, 0, int(0.05 * SR))
    truth = [(lab, a, min(b, seconds)) for lab, a, b in truth if a < seconds]
    return y, truth


def track_silent(seconds: float = 20.0) -> tuple[np.ndarray, list]:
    return np.zeros(int(seconds * SR), dtype=np.float32), [("silence", 0.0, seconds)]


def track_demo() -> tuple[np.ndarray, list]:
    y, sr = sf.read(str(DEMO_TRACK), dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    if sr != SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR)
    return y, [(lab, float(a), float(b)) for lab, a, b in DEMO_SECTIONS]


TRACKS = {
    "demo": track_demo,
    "vcb": track_vcb,
    "through": track_through,
    "loop": track_loop,
    "short8": lambda: track_short(8.0),
    "short12": lambda: track_short(12.0),
    "short25": lambda: track_short(25.0),
}
NORMAL = ("demo", "vcb", "through", "loop")  # long enough for 3-5 excerpts
CONTRASTING = ("vcb", "demo")  # tracks whose ground truth contains contrasting sections


# =============================================================================== independent similarity
@dataclass
class Audio:
    y: np.ndarray
    truth: list[tuple[str, float, float]]

    @property
    def duration(self) -> float:
        return len(self.y) / SR

    @property
    def frames(self) -> tuple[np.ndarray, np.ndarray, float]:
        if not hasattr(self, "_frames"):
            hop = 512
            mf = librosa.feature.mfcc(y=self.y, sr=SR, n_mfcc=20, hop_length=hop)[1:]  # drop loudness c0
            mu, sd = mf.mean(axis=1, keepdims=True), mf.std(axis=1, keepdims=True) + 1e-9
            ch = librosa.feature.chroma_stft(y=self.y, sr=SR, hop_length=hop)
            self._frames = ((mf - mu) / sd, ch, hop / SR)
        return self._frames

    def descriptor(self, a: float, b: float) -> tuple[np.ndarray, np.ndarray]:
        mf, ch, hop = self.frames
        i0, i1 = int(a / hop), max(int(a / hop) + 1, int(b / hop))
        return mf[:, i0:i1].mean(axis=1), ch[:, i0:i1].mean(axis=1)

    def label_of(self, a: float, b: float) -> str:
        """Ground-truth section that covers most of [a, b]."""
        return max(self.truth, key=lambda s: max(0.0, min(b, s[2]) - max(a, s[1])))[0]


def _cos(u: np.ndarray, v: np.ndarray) -> float:
    nu, nv = np.linalg.norm(u), np.linalg.norm(v)
    if nu < 1e-9 or nv < 1e-9:
        return 1.0  # two silent/featureless windows are indistinguishable
    return float(np.dot(u, v) / (nu * nv))


def independent_similarity(audio: Audio, x: tuple[float, float], z: tuple[float, float]) -> float:
    """½·timbre + ½·harmony, each a cosine mapped into [0, 1]. QA's own measure."""
    m1, c1 = audio.descriptor(*x)
    m2, c2 = audio.descriptor(*z)
    timbre = (_cos(m1, m2) + 1) / 2
    harmony = _cos(c1, c2)  # chroma is non-negative: already in [0, 1]
    return round(0.5 * timbre + 0.5 * harmony, 4)


def mean_pairwise(audio: Audio, spans: list[tuple[float, float]]) -> float:
    pairs = list(itertools.combinations(spans, 2))
    if not pairs:
        return float("nan")
    return round(float(np.mean([independent_similarity(audio, p, q) for p, q in pairs])), 4)


def overlap_ratio(x: tuple[float, float], z: tuple[float, float]) -> float:
    inter = max(0.0, min(x[1], z[1]) - max(x[0], z[0]))
    return inter / min(x[1] - x[0], z[1] - z[0])


# =============================================================================== engine plumbing
def engine_settings(**overrides) -> EngineSettings:
    """Real backend Settings -> build_engine_settings, as the API process does."""
    import shutil

    from app.config import Settings, build_engine_settings

    base = {"_env_file": None, "app_env": "test", "app_host": "127.0.0.1", "demo_mode": True,
            "anthropic_api_key": None, "pexels_api_key": None,
            "ffmpeg_path": shutil.which("ffmpeg"), "ffprobe_path": shutil.which("ffprobe")}
    base.update(overrides)
    return build_engine_settings(Settings(**base))


def music_engine(es: EngineSettings | None = None):
    from app.services.music import get_engine

    eng = get_engine(es or engine_settings())
    assert type(eng).__module__.startswith("app.services.music"), "needs the REAL music engine"
    return eng


@cache
def audio(name: str) -> Audio:
    return Audio(*TRACKS[name]())


_CANON: dict[str, Path] = {}


def canonical(name: str, tmp: Path) -> Path:
    if name not in _CANON:
        d = tmp / name
        d.mkdir(parents=True, exist_ok=True)
        src = d / "upload"  # no client-derived extension
        sf.write(str(src), audio(name).y, SR, subtype="PCM_16", format="WAV")
        (d / "canon").mkdir(exist_ok=True)
        _CANON[name] = music_engine().normalize(src, d / "canon").path
    return _CANON[name]


def analyze(name: str, tmp: Path, es: EngineSettings | None = None) -> tuple[MusicAnalysisResult, float]:
    path = canonical(name, tmp)
    t0 = time.perf_counter()
    res = music_engine(es).analyze(path, CampaignBrief(song_title="QA", artist_name="QA"))
    return res, time.perf_counter() - t0


def spans_of(segs) -> list[tuple[float, float]]:
    return [(float(s.start_s), float(s.end_s)) for s in segs]


def legacy_spans(res: MusicAnalysisResult) -> list[tuple[float, float]]:
    """The PREVIOUS (round-1) selector on the same stored analysis.

    Before the diversity branch was merged ``segments.propose`` was the legacy selector; after the merge the
    implementer kept it as ``segments.propose_legacy(ctx, warnings)``.
    """
    from app.services.music import segments as seg

    ctx = seg.Context.from_analysis(res)
    fn = getattr(seg, "propose_legacy", None) or seg.propose
    return spans_of(fn(ctx, []))


def diversity_merged() -> bool:
    from app.services.music import segments as seg

    return hasattr(seg, "propose_legacy")


needs_merge = pytest.mark.skipif("not diversity_merged()",
                                 reason="diversity-aware selection not merged yet (pre-merge baseline run)")


@pytest.fixture(scope="module")
def tmp(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("qa3-diversity")


@pytest.fixture(scope="module")
def results(tmp) -> dict[str, tuple[MusicAnalysisResult, float]]:
    return {name: analyze(name, tmp) for name in TRACKS}


# =============================================================================== self-checks of the QA measure
def test_qa_similarity_measure_is_sane():
    """The independent measure must separate the synthesized sections before it can judge anything."""
    a = audio("vcb")
    sec = {lab: (s, e) for lab, s, e in a.truth}  # last occurrence of each label
    ch1 = next((s, e) for lab, s, e in a.truth if lab == "chorus")
    same = independent_similarity(a, ch1, sec["chorus"])
    assert same > 0.95, same
    for other in ("verse", "bridge", "drop"):
        assert independent_similarity(a, sec["chorus"], sec[other]) < same - 0.1, other
    assert independent_similarity(a, ch1, sec["bridge"]) == independent_similarity(a, sec["bridge"], ch1)


# =============================================================================== hard constraints
@pytest.mark.parametrize("name", list(TRACKS))
def test_bounds_overlap_and_count(results, name):
    res, _ = results[name]
    spans = spans_of(res.segments)
    dur = res.track.duration_s
    for a, b in spans:
        assert 0 <= a < b <= dur + 1e-3
        assert MIN_SEGMENT_S - 1e-6 <= b - a <= MAX_SEGMENT_S + 1e-6
    for x, z in itertools.combinations(spans, 2):
        assert overlap_ratio(x, z) <= MAX_OVERLAP + 1e-6, (name, x, z)
    if name in NORMAL:
        assert 3 <= len(spans) <= 5, (name, spans)
    else:
        assert 1 <= len(spans) <= 5


def test_silent_track_is_handled(tmp):
    """Silent input: either a valid analysis or a clean contract EngineError — never a crash."""
    TRACKS["silent"] = track_silent
    try:
        try:
            res, _ = analyze("silent", tmp)
        except EngineError as exc:
            assert exc.code == "unsupported_media"
            return
        MusicAnalysisResult.model_validate(res.model_dump())
        for a, b in spans_of(res.segments):
            assert MIN_SEGMENT_S - 1e-6 <= b - a <= MAX_SEGMENT_S + 1e-6
    finally:
        TRACKS.pop("silent", None)


# =============================================================================== honesty / compatibility
@pytest.mark.parametrize("name", NORMAL)
def test_score_is_own_suitability(results, name):
    """``score`` equals score_segment on the same range (not an MMR value)."""
    res, _ = results[name]
    eng = music_engine()
    for s in res.segments:
        again = eng.score_segment(res, s.start_s, s.end_s)
        assert again.score == pytest.approx(s.score, abs=0.05), (name, s.start_s, s.end_s)


def test_determinism(tmp):
    a, _ = analyze("vcb", tmp)
    b, _ = analyze("vcb", tmp)
    assert [(s.start_s, s.end_s, s.score, s.score_components) for s in a.segments] == \
           [(s.start_s, s.end_s, s.score, s.score_components) for s in b.segments]


def test_demo_analysis_under_5s(results):
    # warm call already done in `results`; measure a fresh run on the canonical demo file
    _, elapsed = results["demo"]
    assert elapsed < 5.0, elapsed


def test_api_response_validates(env):
    """Through the real HTTP API (integration env fixture): analysis + segments validate."""
    from soundseed_contracts.api import AnalysisOut, SegmentList

    c = env.analyzed_campaign()
    a = env.get(f"campaigns/{c['id']}/analysis")
    assert a.status_code == 200, a.text
    AnalysisOut.model_validate(a.json())
    s = env.get(f"campaigns/{c['id']}/segments")
    assert s.status_code == 200, s.text
    items = SegmentList.model_validate(s.json()).items
    assert 3 <= len(items) <= 5


# =============================================================================== diversity (post-merge)
@needs_merge
@pytest.mark.parametrize("name", CONTRASTING)
def test_new_selection_less_similar_than_legacy(results, name):
    res, _ = results[name]
    au = audio(name)
    new, old = spans_of(res.segments), legacy_spans(res)
    assert mean_pairwise(au, new) < mean_pairwise(au, old), (name, new, old)


@needs_merge
@pytest.mark.parametrize("name", CONTRASTING)
def test_new_selection_covers_more_sections(results, name):
    res, _ = results[name]
    au = audio(name)
    new = {au.label_of(*s) for s in spans_of(res.segments)}
    old = {au.label_of(*s) for s in legacy_spans(res)}
    assert len(new) > len(old), (name, new, old)


@needs_merge
@pytest.mark.parametrize("name", NORMAL)
def test_quality_floor(results, name):
    res, _ = results[name]
    ratio = engine_settings().segment_min_relevance_ratio
    best = max(s.score for s in res.segments)
    low = [s for s in res.segments if s.score < ratio * best - 1e-6]
    if low:
        # documented fallback: a warning naming the floor AND a marker in each filled excerpt's explanation
        assert any("lower-scoring excerpt" in w for w in res.warnings), (name, [s.score for s in low], res.warnings)
        assert all("below the quality floor" in s.explanation.lower() for s in low), name


@needs_merge
@pytest.mark.parametrize("name", NORMAL)
@pytest.mark.parametrize("ratio", (0.6, 0.9))
def test_quality_floor_configured(tmp, name, ratio):
    """Same rule at a stricter floor set through the backend settings."""
    res, _ = analyze(name, tmp, engine_settings(segment_min_relevance_ratio=ratio))
    best = max(s.score for s in res.segments)
    for s in res.segments:
        if s.score < ratio * best - 1e-6:
            assert "below the quality floor" in s.explanation.lower(), (name, ratio, s.score, best)
            assert any("lower-scoring excerpt" in w for w in res.warnings)


def _relevance_ranking(res: MusicAnalysisResult) -> list[tuple[float, float]]:
    """QA's own pure relevance ranking over the engine's candidate pool: greedy by score with the hard
    non-overlap rule, 3 picks + optional 4th/5th at >= 85 % of best (the documented round-1 count rule)."""
    from app.services.music import segments as seg

    pool = seg.candidates(seg.Context.from_analysis(res), [])
    chosen: list[tuple[float, float, float]] = []
    for sc, a, b, _ in sorted(pool, key=lambda c: (-c[0], c[1], c[2])):
        if len(chosen) == 5:
            break
        if all(overlap_ratio((a, b), (x, y)) <= MAX_OVERLAP + 1e-6 for _, x, y in chosen):
            chosen.append((sc, a, b))
    best = chosen[0][0]
    kept = chosen[:3] + [c for c in chosen[3:] if c[0] >= 0.85 * best]
    return sorted((round(a, 3), round(b, 3)) for _, a, b in kept)


@needs_merge
@pytest.mark.parametrize("name", NORMAL)
def test_weight_zero_is_relevance_ranking(tmp, name):
    res, _ = analyze(name, tmp, engine_settings(segment_diversity_weight=0.0))
    assert sorted((round(a, 3), round(b, 3)) for a, b in spans_of(res.segments)) == _relevance_ranking(res), name


WEIGHT_SWEEP = (0.0, 0.2, 0.35, 0.5, 0.7, 1.0)


@needs_merge
@pytest.mark.parametrize("name", [
    "vcb", "through", "loop",
    "demo",  # Q-101 fixed by music-engine-3 (round 4): the strict-xfail marker was removed by the manager
])
def test_weight_monotone(tmp, name):
    """Raising the diversity weight never increases QA's independently measured similarity (tol 0.02)."""
    au = audio(name)
    sims = []
    for w in WEIGHT_SWEEP:
        res, _ = analyze(name, tmp, engine_settings(segment_diversity_weight=w))
        sims.append(mean_pairwise(au, spans_of(res.segments)))
    for lo, hi in itertools.pairwise(sims):
        assert hi <= lo + 0.02, (name, sims)  # QA tolerance: 0.02 on QA's own similarity


def test_env_vars_reach_engine(monkeypatch):
    monkeypatch.setenv("SEGMENT_DIVERSITY_WEIGHT", "0.8")
    monkeypatch.setenv("SEGMENT_MIN_RELEVANCE_RATIO", "0.4")
    es = engine_settings()
    assert es.segment_diversity_weight == pytest.approx(0.8)
    assert es.segment_min_relevance_ratio == pytest.approx(0.4)


@pytest.mark.parametrize("var,value", [("SEGMENT_DIVERSITY_WEIGHT", "1.5"), ("SEGMENT_DIVERSITY_WEIGHT", "-0.1"),
                                       ("SEGMENT_MIN_RELEVANCE_RATIO", "2"), ("SEGMENT_DIVERSITY_WEIGHT", "abc")])
def test_env_vars_invalid_rejected(monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ValidationError):  # from backend Settings (or EngineSettings)
        engine_settings()


# =============================================================================== comparison table
def comparison_rows(tmp: Path, names=tuple(TRACKS)) -> list[dict]:
    rows = []
    for name in names:
        res, elapsed = analyze(name, tmp)
        au = audio(name)
        for label, spans in (("legacy", legacy_spans(res)), ("new", spans_of(res.segments))):
            centers = [(a + b) / 2 for a, b in spans]
            rows.append({
                "track": name, "selector": label, "n": len(spans),
                "excerpts": " ".join(f"{a:.1f}-{b:.1f}({au.label_of(a, b)})" for a, b in spans),
                "sections": len({au.label_of(a, b) for a, b in spans}),
                "mean_sim": mean_pairwise(au, spans),
                "max_sim": round(max((independent_similarity(au, p, q)
                                      for p, q in itertools.combinations(spans, 2)), default=float("nan")), 4),
                "min_center_gap": round(min((abs(p - q) for p, q in itertools.combinations(centers, 2)),
                                            default=float("nan")), 1),
                "analysis_s": round(elapsed, 2),
            })
    return rows


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rows = comparison_rows(Path(d))
    cols = ["track", "selector", "n", "excerpts", "sections", "mean_sim", "max_sim", "min_center_gap", "analysis_s"]
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in rows:
        print("| " + " | ".join(str(r[c]) for c in cols) + " |")
