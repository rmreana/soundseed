"""Storyboard -> 9:16 MP4 renderer.

Pipeline (all files live in a private work dir inside ``request.output_dir``):
1. audio: exact sample slice of the canonical WAV with short fades (soundfile);
2. visuals per scene: pinned/unpinned user assets -> AI video clip (Gemini Omni, opt-in, paid,
   capped per video; hook + longest scenes first) -> AI image (Google Gemini, opt-in, paid, capped per
   video, generated concurrently) -> Pexels stock (opt-in) -> local procedural; a ``UsedAsset`` is recorded
   for every scene. Generated clips are validated as untrusted media and their audio is always dropped;
3. scene clips: stills get Ken Burns motion rendered with Pillow and piped as
   raw frames to libx264; videos are looped/trimmed and cover-cropped by FFmpeg;
   clips render in parallel;
4. compose: transitions (cut / fade-through-black / crossfade), beat pulse,
   Pillow-rasterized text overlays, audio mux -> MP4 (+faststart) and JPEG thumb;
5. verify with ffprobe; raise ``EngineError("render_failed", retryable=True)``
   if the file is not what was asked for.

Filter graphs contain only numbers this module computes and fixed keywords;
no user/AI text ever reaches FFmpeg (text is rasterized by ``text.py``).
"""
from __future__ import annotations

import hashlib
import math
import shutil
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import numpy as np
import soundfile as sf
from PIL import Image, ImageOps
from soundseed_contracts.engines import (
    EngineError,
    EngineSettings,
    ProgressCallback,
    SpendGuard,
)
from soundseed_contracts.enums import (
    AssetKind,
    AssetSource,
    Motion,
    RenderQuality,
    TransitionIn,
)
from soundseed_contracts.models import (
    MAX_SCENES,
    MAX_SEGMENT_S,
    MediaProbe,
    RenderRequest,
    RenderResult,
    UsedAsset,
    UserAsset,
)
from soundseed_contracts.secrets import usable_secret

from . import ai_image, ai_video, paths, procedural, text
from .ffmpeg import (
    MP4_FORMATS,
    PNG_FORMATS,
    RAW_FORMATS,
    WAV_FORMATS,
    Canceled,
    FFmpeg,
    file_arg,
    input_args,
    run,
)
from .media import (
    MediaLimits,
    _is_image_magic,
    _looks_like_mp4,
    open_image_safely,
    reencode_video,
    validate_media,
    validate_video,
)

FPS = 30
SIZES = {RenderQuality.FINAL: (1080, 1920), RenderQuality.PREVIEW: (540, 960)}
OVERSCAN = 1.18  # still sources are this much larger than the frame (room for motion)
MAX_ZOOM = 1.15
AUDIO_FADE_IN_S = 0.12
AUDIO_FADE_OUT_S = 0.35
VIDEO_FADE_OUT_S = 0.3
USER_LICENSE = "Provided by the user"
DURATION_TOLERANCE_S = 0.25
AI_CONCURRENCY = 3
AI_PROVIDER_LABEL = "gemini"
# HTTP statuses meaning the provider refuses this key (quota/billing: 429; key/permission: 401, 403). Once seen,
# no further AI-image attempt is made in the render: each would be refused the same way.
PROVIDER_REFUSAL_STATUS = frozenset({401, 403, 429})
AI_REFUSED_WARNING = ("AI images unavailable: the image provider refused the request (quota, billing or API key "
                      "permissions) — local visuals were used. Check the provider account, then re-render.")
AI_VIDEO_CONCURRENCY = 3
AI_VIDEO_DURATION_TOLERANCE_S = 1.0  # a generated clip may be this much longer than requested
# Fixed, safe warnings (never provider text).
AI_VIDEO_FAILED_WARNING = "Some AI video clips could not be generated; other visuals were used for those scenes."
AI_VIDEO_REFUSED_WARNING = ("AI video unavailable: the video provider refused the request (quota, billing, model "
                            "access or API key permissions) — other visuals were used. Check the provider account, "
                            "then re-render.")
AI_VIDEO_STOPPED_WARNING = ("AI video generation stopped: not authorized by the campaign's consent or spend limits; "
                            "remaining scenes used other visuals.")
# Crop windows (fractions of the source) used when a scene reuses an AI image generated for another scene.
REUSE_CROPS = ((0.08, 0.06, 0.92, 0.86), (0.0, 0.14, 0.84, 0.94), (0.16, 0.0, 1.0, 0.8), (0.1, 0.12, 0.9, 0.92))
_MOTION_ALTERNATIVES = (Motion.ZOOM_OUT, Motion.PAN_LEFT, Motion.PAN_UP, Motion.ZOOM_IN, Motion.PAN_RIGHT,
                        Motion.PAN_DOWN)


LEGIBILITY_WARNING_PREFIX = "Text legibility:"


def legibility_warning(sprites: list[text.TextSprite]) -> str | None:
    """One warning per render, only when the contrast guarantee had to correct something. Fixed wording with
    computed numbers only (never user text)."""
    fixed = [s for s in sprites if s.correction]
    if not fixed:
        return None
    before = min(s.contrast_before or 0.0 for s in fixed)
    after = min(s.contrast or 0.0 for s in fixed)
    return (f"{LEGIBILITY_WARNING_PREFIX} {len(fixed)} of {len(sprites)} text overlays were below the WCAG "
            f"{text.MIN_CONTRAST:g}:1 contrast target against the video (lowest {before:.1f}:1), so a soft "
            f"backdrop or dark text was added; lowest contrast now {after:.1f}:1.")


@dataclass
class SceneVisual:
    kind: str  # "image" | "video"
    used: UsedAsset
    image_path: Path | None = None  # validated still (user/stock)
    video_path: Path | None = None  # validated video (user/stock)
    procedural_seed: int = 0
    procedural_style: str = ""
    mood: str | None = None
    palette: tuple[str, ...] = ()
    subcrop: tuple[float, float, float, float] | None = None  # fractional box applied before cover-crop


@dataclass
class ScenePlan:
    index: int
    start_f: int  # first frame on the output timeline
    frames: int  # visible frames (without overlap)
    overlap_f: int  # extra frames rendered for the NEXT scene's transition
    transition_in: TransitionIn
    motion: Motion
    text: str | None
    visual: SceneVisual | None = None
    clip: Path | None = None


@dataclass
class _Progress:
    """Thread-safe, throttled progress reporting.

    If the callback raises (e.g. the backend's ``Canceled`` on job cancel) the
    exception is stored; ``check()`` re-raises it and running FFmpeg children
    are killed via ``run(cancel_check=...)`` (F-019)."""

    cb: ProgressCallback | None
    lock: threading.Lock = field(default_factory=threading.Lock)
    last: float = -1.0
    error: BaseException | None = None

    def __call__(self, frac: float, msg: str, force: bool = False) -> None:
        if self.cb is None or self.error is not None:
            return
        frac = max(0.0, min(1.0, frac))
        with self.lock:
            if not force and frac - self.last < 0.02:
                return
            self.last = frac
            try:
                self.cb(round(frac, 4), msg)
            except BaseException as exc:  # noqa: BLE001 - stored and re-raised on the job thread
                self.error = exc
        self.check()

    def pending(self) -> BaseException | None:
        return self.error

    def check(self) -> None:
        if self.error is not None:
            raise self.error


def _ease(p: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, p)))


def motion_box(motion: Motion, p: float, sw: int, sh: int) -> tuple[float, float, float, float]:
    """Crop window (x0, y0, x1, y1) in source pixels at eased progress p."""
    e = _ease(p)
    if motion == Motion.ZOOM_IN:
        z, cx, cy = 1.0 + (MAX_ZOOM - 1.0) * e, 0.5, 0.5 - 0.03 * e
    elif motion == Motion.ZOOM_OUT:
        z, cx, cy = MAX_ZOOM - (MAX_ZOOM - 1.0) * e, 0.5, 0.47 + 0.03 * e
    elif motion == Motion.STATIC:
        z, cx, cy = 1.06, 0.5, 0.5
    else:
        z = 1.12
        travel = 0.85
        a, b = 0.5 - travel / 2, 0.5 + travel / 2  # fraction of available travel
        cx = cy = 0.5
        if motion == Motion.PAN_LEFT:
            cx = b + (a - b) * e
        elif motion == Motion.PAN_RIGHT:
            cx = a + (b - a) * e
        elif motion == Motion.PAN_UP:
            cy = b + (a - b) * e
        elif motion == Motion.PAN_DOWN:
            cy = a + (b - a) * e
    ww, wh = sw / z, sh / z
    x0 = (sw - ww) * cx
    y0 = (sh - wh) * cy
    return (x0, y0, x0 + ww, y0 + wh)


def cover_crop(im: Image.Image, w: int, h: int,
               subcrop: tuple[float, float, float, float] | None = None) -> Image.Image:
    """Scale to cover w x h and crop (slightly above centre, where subjects usually are)."""
    if subcrop is not None:
        x0, y0, x1, y1 = subcrop
        box = (round(x0 * im.width), round(y0 * im.height), round(x1 * im.width), round(y1 * im.height))
        if box[2] - box[0] >= 16 and box[3] - box[1] >= 16:
            im = im.crop(box)
    return ImageOps.fit(im.convert("RGB"), (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))


class Renderer:
    def __init__(self, settings: EngineSettings, ff: FFmpeg):
        self.settings = settings
        self.ff = ff
        self.limits = MediaLimits(
            max_bytes=min(settings.max_upload_bytes, settings.max_download_bytes),
            max_image_pixels=settings.max_image_pixels,
            max_video_s=float(settings.max_user_video_duration_s),
        )
        # Test seams for the egress client (mocked transport / DNS). None = real network stack.
        self.egress_transport = None
        self.egress_resolver = None

    # ---- public -------------------------------------------------------------
    def render(self, req: RenderRequest, progress: ProgressCallback | None, spend: SpendGuard | None) -> RenderResult:
        t0 = time.monotonic()
        prog = _Progress(progress)
        prog(0.0, "Preparing render", force=True)
        scenes = req.concept.scenes
        total = float(req.concept.total_duration_s)
        if len(scenes) > MAX_SCENES or not (0.5 <= total <= MAX_SEGMENT_S + 0.05):
            raise EngineError("invalid_concept", "The storyboard is too long for a short-form video.", detail="scene/duration cap")
        if total > (req.segment_end_s - req.segment_start_s) + 0.05:
            raise EngineError("invalid_concept", "The storyboard is longer than the selected excerpt.", detail="total > segment")
        width, height = SIZES[RenderQuality(req.quality)]

        out_root = paths.safe_root(req.output_dir)
        work = paths.child(out_root, f"work_{paths.token()}")
        work.mkdir()
        video_path = paths.child(out_root, f"video_{paths.token()}.mp4")
        thumb_path = paths.child(out_root, f"thumb_{paths.token()}.jpg")
        warnings: list[str] = []
        ok = False
        try:
            audio = self._audio_excerpt(req, total, work)
            prog(0.04, "Audio excerpt ready", force=True)

            plans = self._plan(req, total)
            self._resolve_visuals(req, plans, work, warnings, spend, prog, width, height)
            prog(0.15, "Visuals ready", force=True)

            self._render_clips(plans, work, width, height, prog, req.quality)
            prog(0.72, "Scenes rendered", force=True)

            sprites = self._text_sprites(req, plans, work, width, height, warnings)
            self._compose(req, plans, sprites, audio, total, video_path, prog)
            prog(0.96, "Verifying output", force=True)

            probe = self._verify(video_path, width, height, total)
            self._thumbnail(video_path, thumb_path, plans, total)
            used = [p.visual.used for p in plans if p.visual is not None]
            prog(1.0, "Render complete", force=True)
            result = RenderResult(
                video_path=video_path,
                thumbnail_path=thumb_path,
                probe=probe,
                used_assets=used,
                render_seconds=round(time.monotonic() - t0, 3),
                warnings=list(dict.fromkeys(w[:500] for w in warnings))[:20],
            )
            ok = True
            return result
        finally:
            if paths.inside(out_root, work) and work != out_root:
                shutil.rmtree(work, ignore_errors=True)
            if not ok:
                video_path.unlink(missing_ok=True)
                thumb_path.unlink(missing_ok=True)

    # ---- audio --------------------------------------------------------------
    def _audio_excerpt(self, req: RenderRequest, total: float, work: Path) -> Path:
        src = Path(req.audio_path)
        try:
            if not src.is_file():
                raise EngineError("render_failed", "The song audio is missing.", detail="audio path not a file")
            info = sf.info(str(src))
            sr = int(info.samplerate)
            start = round(req.segment_start_s * sr)
            n = round(total * sr)
            if start >= info.frames:
                raise EngineError("invalid_concept", "The excerpt starts after the end of the song.", detail="start beyond audio")
            data, _ = sf.read(str(src), start=start, frames=n, dtype="float32", always_2d=True)
        except EngineError:
            raise
        except (RuntimeError, OSError, ValueError, sf.LibsndfileError):
            raise EngineError("render_failed", "The song audio could not be read.", detail="soundfile read failed") from None
        if len(data) < n:
            if n - len(data) > int(0.05 * sr):
                raise EngineError("invalid_concept", "The excerpt runs past the end of the song.", detail="excerpt beyond audio")
            data = np.vstack([data, np.zeros((n - len(data), data.shape[1]), dtype=np.float32)])
        fi, fo = int(AUDIO_FADE_IN_S * sr), int(AUDIO_FADE_OUT_S * sr)
        if fi > 0 and n > fi:
            data[:fi] *= np.sin(np.linspace(0, np.pi / 2, fi, dtype=np.float32))[:, None] ** 2
        if fo > 0 and n > fo + fi:
            data[-fo:] *= np.cos(np.linspace(0, np.pi / 2, fo, dtype=np.float32))[:, None] ** 2
        dst = paths.child(work, "audio.wav")
        sf.write(str(dst), data, sr, subtype="PCM_16", format="WAV")
        return dst

    # ---- planning -----------------------------------------------------------
    def _plan(self, req: RenderRequest, total: float) -> list[ScenePlan]:
        scenes = req.concept.scenes
        bounds = [round(s.start_s * FPS) for s in scenes] + [round(total * FPS)]
        bounds[0] = 0
        plans: list[ScenePlan] = []
        for i, s in enumerate(scenes):
            frames = max(1, bounds[i + 1] - bounds[i])
            plans.append(ScenePlan(i, bounds[i], frames, 0, TransitionIn(s.transition_in), Motion(s.motion), s.on_screen_text))
        for i in range(1, len(plans)):
            tr = plans[i].transition_in
            if tr == TransitionIn.CUT:
                continue
            want = 0.4 if tr == TransitionIn.CROSSFADE else 0.3
            ov = round(want * FPS)
            ov = min(ov, int(0.45 * min(plans[i - 1].frames, plans[i].frames)))
            plans[i - 1].overlap_f = max(0, ov)
        return plans

    # ---- visuals ------------------------------------------------------------
    def _resolve_visuals(self, req, plans, work, warnings, spend, prog, width, height) -> None:
        concept = req.concept
        assets: dict[str, UserAsset] = {a.id: a for a in req.user_assets}
        usable: dict[str, bool] = {}

        def check(asset: UserAsset) -> bool:
            if asset.id not in usable:
                usable[asset.id] = self._user_asset_ok(asset)
                if not usable[asset.id]:
                    warnings.append("A provided media file could not be used and was replaced.")
            return usable[asset.id]

        pinned = {s.asset_id for s in concept.scenes if s.asset_id}
        pool = [a for a in req.user_assets if a.id not in pinned]
        mood = procedural.detect_mood(concept.visual_direction, *(s.visual_prompt for s in concept.scenes))
        concept_seed = procedural.seed_from(concept.id, *concept.palette)
        k = 0
        remaining = []  # (plan, scene) pairs without a user asset
        for plan, scene in zip(plans, concept.scenes, strict=True):
            chosen: UserAsset | None = None
            if scene.asset_id:
                a = assets.get(scene.asset_id)
                if a is not None and check(a):
                    chosen = a
                elif a is None:
                    warnings.append(f"Scene {scene.index + 1}: the pinned media was not provided; used another visual.")
            if chosen is None and pool:
                for _ in range(len(pool)):
                    cand = pool[k % len(pool)]
                    k += 1
                    if check(cand):
                        chosen = cand
                        break
            if chosen is not None:
                used = UsedAsset(scene_index=scene.index, source=AssetSource.USER_UPLOAD, provider="user-upload",
                                 license=USER_LICENSE, asset_id=chosen.id)
                if chosen.kind == AssetKind.VIDEO:
                    plan.visual = SceneVisual("video", used, video_path=Path(chosen.path))
                else:
                    plan.visual = SceneVisual("image", used, image_path=Path(chosen.path))
                continue
            remaining.append((plan, scene))

        ai_videos, ai_video_client = self._ai_videos(req, plans, [s for _p, s in remaining], work, warnings, spend,
                                                     prog)
        if ai_videos:
            for plan, scene in remaining:
                if scene.index in ai_videos:
                    plan.visual = SceneVisual("video", self._ai_video_used(scene.index, ai_video_client),
                                              video_path=ai_videos[scene.index])
            remaining = [(p, s) for p, s in remaining if s.index not in ai_videos]

        ai_images, ai_attempted = self._ai_images(req, [s for _p, s in remaining], work, warnings, spend, prog)
        ai_pool = [ai_images[i] for i in sorted(ai_images)]
        reuse_n = 0
        stock = self._stock_client(req, spend)
        stock_failures = 0
        used_stock_ids: set[str] = set()
        for plan, scene in remaining:
            if scene.index in ai_images:
                plan.visual = SceneVisual("image", self._ai_used(scene.index), image_path=ai_images[scene.index])
                continue
            if ai_pool and scene.index not in ai_attempted:
                # Over the per-video cap: reuse a generated image with a different crop and motion.
                src_path = ai_pool[reuse_n % len(ai_pool)]
                plan.visual = SceneVisual("image", self._ai_used(scene.index), image_path=src_path,
                                          subcrop=REUSE_CROPS[reuse_n % len(REUSE_CROPS)])
                alt = _MOTION_ALTERNATIVES[(reuse_n + scene.index) % len(_MOTION_ALTERNATIVES)]
                plan.motion = alt if alt != plan.motion else _MOTION_ALTERNATIVES[(reuse_n + scene.index + 1)
                                                                                  % len(_MOTION_ALTERNATIVES)]
                reuse_n += 1
                continue

            if stock is not None and stock_failures < 2:
                vis = self._stock_visual(stock, scene, work, used_stock_ids)
                if isinstance(vis, SceneVisual):
                    plan.visual = vis
                    prog(0.04 + 0.11 * (scene.index + 1) / len(plans), "Fetching stock visuals")
                    continue
                if vis == "stop":
                    stock_failures = 99
                    warnings.append("Stock visuals were not authorized for this campaign; local visuals were used.")
                elif vis == "error":
                    stock_failures += 1
                    if stock_failures == 1:
                        warnings.append("Stock visuals were unavailable for some scenes; local visuals were used.")

            style = procedural.pick_style(concept_seed, scene.index, mood)
            plan.visual = SceneVisual(
                "image",
                UsedAsset(scene_index=scene.index, source=AssetSource.LOCAL_PROCEDURAL, provider=procedural.PROVIDER,
                          license=procedural.LICENSE),
                procedural_seed=procedural.seed_from(concept.id, scene.index, scene.visual_prompt),
                procedural_style=style,
                mood=mood,
                palette=tuple(concept.palette),
            )

    # ---- AI video (VIDEO_PROVIDER=veo -> Google Gemini Omni) -------------------------------------------------------------
    @staticmethod
    def _ai_video_used(scene_index: int, client) -> UsedAsset:
        return UsedAsset(scene_index=scene_index, source=AssetSource.AI_VIDEO, provider=client.provider,
                         license=client.license)

    def _ai_video_client(self, req: RenderRequest, spend: SpendGuard | None, warnings: list[str]):
        """The selected AI-video client (``ai_video.py``), or None when AI video must not / cannot be used
        (=> zero requests)."""
        s = self.settings
        if (s.video_provider not in ai_video.AI_VIDEO_PROVIDERS or s.demo_mode or not req.external_providers_consent
                or spend is None or s.max_ai_video_clips_per_video <= 0 or not ai_video.provider_key_configured(s)):
            return None
        try:
            return ai_video.build_ai_video_client(s, spend, self.egress_transport, resolver=self.egress_resolver)
        except (EngineError, ValueError):
            warnings.append("AI video generation is misconfigured; other visuals were used.")
            return None

    @staticmethod
    def ai_video_targets(plans: list[ScenePlan], scenes, cap: int) -> list:
        """Scenes that get an AI clip: the opening (hook) scene first, then the longest; at most ``cap``."""
        frames = {p.index: p.frames for p in plans}
        order = sorted(scenes, key=lambda sc: (sc.index != 0, -frames.get(sc.index, 0), sc.index))
        return order[: max(0, int(cap))]

    def _ai_videos(self, req: RenderRequest, plans, scenes, work: Path, warnings: list[str], spend,
                   prog: _Progress) -> tuple[dict[int, Path], object]:
        """Generate up to ``max_ai_video_clips_per_video`` clips concurrently; {scene_index: validated mp4}.

        A failing clip affects only its scene (one fixed warning); a refusal of the key/quota/model or a
        spend/consent denial stops every further AI-video attempt of this render. Cancellation is checked
        every second while clips are generating.
        """
        if not scenes:
            return {}, None
        client = self._ai_video_client(req, spend, warnings)
        if client is None:
            return {}, None
        s = self.settings
        targets = self.ai_video_targets(plans, scenes, s.max_ai_video_clips_per_video)
        frames = {p.index: p.frames for p in plans}
        jobs: dict[str, tuple[int, list[int]]] = {}  # prompt -> (seconds, scene indexes): no re-buying
        for sc in targets:
            prompt = ai_video.build_prompt(sc.visual_prompt, req.concept.visual_direction)
            secs = client.clip_seconds(frames[sc.index] / FPS, s.max_ai_video_clip_seconds)
            old = jobs.get(prompt)
            jobs[prompt] = (max(secs, old[0]) if old else secs, (old[1] if old else []) + [sc.index])
        stop = threading.Event()
        refused = threading.Event()
        failed = threading.Event()

        def one(prompt: str, secs: int) -> Path | None:
            if stop.is_set():
                return None
            try:
                # Cooperative cancel: a polling adapter stops waiting (and cancels upstream) on job cancel.
                data = client.generate(prompt, secs, should_stop=lambda: prog.pending() is not None)
                return self._store_ai_video(data, work, secs)
            except EngineError as exc:
                if exc.code in ("spend_limit", "consent_required"):
                    stop.set()
                elif client.is_stop_error(exc):
                    refused.set()
                    stop.set()
                else:
                    failed.set()
                return None
            except Exception:  # noqa: BLE001 - one scene falls through, never the render
                failed.set()
                return None

        prog(0.04, "Generating AI video clips", force=True)
        timeout = float(s.ai_video_poll_timeout_s)
        pool = ThreadPoolExecutor(max_workers=min(AI_VIDEO_CONCURRENCY, len(jobs)), thread_name_prefix="jp-aivid")
        t0 = time.monotonic()
        try:
            futures = {pool.submit(one, prompt, secs): idxs for prompt, (secs, idxs) in jobs.items()}
            pending = set(futures)
            while pending:
                _done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
                elapsed = time.monotonic() - t0
                prog(0.04 + 0.06 * min(1.0, elapsed / timeout), "Generating AI video clips", force=True)
                if prog.pending() is not None:
                    break
        finally:
            # On cancel, do not wait for in-flight requests: they finish/time out on their own threads and are
            # still settled by the egress client.
            pool.shutdown(wait=prog.pending() is None, cancel_futures=True)
        prog.check()
        out: dict[int, Path] = {}
        for fut, idxs in futures.items():
            path = fut.result() if fut.done() and not fut.cancelled() else None
            if path is not None:
                for i in idxs:
                    out[i] = path
        if refused.is_set():
            warnings.append(AI_VIDEO_REFUSED_WARNING)
        elif stop.is_set():
            warnings.append(AI_VIDEO_STOPPED_WARNING)
        if failed.is_set():
            warnings.append(AI_VIDEO_FAILED_WARNING)
        return out, client

    def _store_ai_video(self, data: bytes, work: Path, secs: int) -> Path:
        """Validate provider bytes as untrusted media (ffprobe allowlists, one video stream, duration, size)
        and re-encode (video only: audio, subtitles, data and metadata dropped)."""
        if not _looks_like_mp4(data[:16]) or len(data) > self.limits.max_bytes:
            raise EngineError("invalid_provider_response", "The AI video provider returned no usable clip.",
                              detail="ai video: bad signature or size")
        max_s = float(secs) + AI_VIDEO_DURATION_TOLERANCE_S
        stage = paths.child(work, f"stage_{paths.token()}")
        stage.mkdir()
        try:
            tmp = paths.child(stage, paths.token())
            tmp.write_bytes(data)
            try:
                validate_video(self.ff, tmp, max_s)
                dst = reencode_video(self.ff, tmp, work, max_s)
            except EngineError as exc:
                if exc.code == "render_timeout":
                    raise
                raise EngineError("invalid_provider_response", "The AI video provider returned no usable clip.",
                                  detail="ai video: media validation refused") from None
            return dst
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    # ---- AI images (Google Gemini) -----------------------------------------
    def _ai_used(self, scene_index: int) -> UsedAsset:
        provider, license_ = ai_image.used_label(self.settings)
        return UsedAsset(scene_index=scene_index, source=AssetSource.AI_IMAGE, provider=provider, license=license_)

    def _ai_client(self, req: RenderRequest, spend: SpendGuard | None, warnings: list[str]):
        """A Gemini image client, or None when AI images must not / cannot be used for this render."""
        s = self.settings
        if (s.image_provider not in ai_image.AI_IMAGE_PROVIDERS or s.demo_mode or not req.external_providers_consent
                or spend is None or s.max_ai_images_per_video <= 0 or not ai_image.provider_key_configured(s)):
            return None
        try:
            return ai_image.build_ai_image_client(s, spend, self.egress_transport, resolver=self.egress_resolver)
        except (EngineError, ValueError):
            warnings.append("AI image generation is misconfigured; local visuals were used.")
            return None

    def _ai_images(self, req: RenderRequest, scenes, work: Path, warnings: list[str], spend, prog: _Progress):
        """Generate up to ``max_ai_images_per_video`` scene images concurrently (<= AI_CONCURRENCY).

        Returns ({scene_index: jpeg_path}, {scene indexes attempted}). Any failure affects only its scene
        (warning added); a spend/consent denial stops every further AI attempt of this render. Scenes with an
        identical prompt share one generation (no re-buying within a render).
        """
        if not scenes:
            return {}, set()
        client = self._ai_client(req, spend, warnings)
        if client is None:
            return {}, set()
        from app.providers.image import build_prompt
        from app.providers.net import http_status_of

        concept = req.concept
        targets = scenes[: max(0, int(self.settings.max_ai_images_per_video))]
        by_prompt: dict[str, list[int]] = {}
        for scene in targets:
            prompt = build_prompt(scene.visual_prompt, concept.visual_direction, list(concept.palette))
            by_prompt.setdefault(prompt, []).append(scene.index)
        stop = threading.Event()
        refused = threading.Event()  # provider refused the key/quota: retrying other scenes cannot help
        lock = threading.Lock()
        done = [0]
        n_jobs = len(by_prompt)

        def one(prompt: str) -> Path | None:
            if stop.is_set() or prog.pending() is not None:
                return None
            try:
                data = client.generate(prompt)
                path = self._store_ai_image(data, work)
            except EngineError as exc:
                if exc.code in ("spend_limit", "consent_required"):
                    stop.set()
                    return None
                if http_status_of(exc) in PROVIDER_REFUSAL_STATUS:  # quota/billing or key/permission
                    refused.set()
                    stop.set()
                    return None
                raise
            finally:
                with lock:
                    done[0] += 1
                    frac = done[0] / n_jobs
                prog(0.04 + 0.08 * frac, "Generating AI images")
            return path

        prog(0.04, "Generating AI images", force=True)
        with ThreadPoolExecutor(max_workers=min(AI_CONCURRENCY, n_jobs), thread_name_prefix="jp-aiimg") as pool:
            futures = {prompt: pool.submit(one, prompt) for prompt in by_prompt}
        prog.check()
        out: dict[int, Path] = {}
        attempted: set[int] = set()
        failed: list[int] = []
        for prompt, fut in futures.items():
            idxs = by_prompt[prompt]
            attempted.update(idxs)
            exc = fut.exception()
            path = None if exc is not None else fut.result()
            if path is not None:
                for i in idxs:
                    out[i] = path
            elif exc is not None or not stop.is_set():
                failed.extend(idxs)
        for i in sorted(failed)[:8]:
            warnings.append(f"Scene {i + 1}: the AI image could not be generated; another visual was used.")
        if refused.is_set():
            warnings.append(AI_REFUSED_WARNING)
        elif stop.is_set():
            warnings.append("AI image generation stopped: not authorized by the campaign's consent or spend "
                            "limits; remaining scenes used other visuals.")
        return out, attempted

    def _store_ai_image(self, data: bytes, work: Path) -> Path:
        """Validate provider bytes with the hardened Pillow path, cover-crop to 9:16, re-encode to JPEG."""
        if not _is_image_magic(data[:16]):
            raise EngineError("invalid_provider_response", "The AI image provider returned no usable image.",
                              detail="ai image: unrecognized signature")
        stage = paths.child(work, f"stage_{paths.token()}")
        stage.mkdir()
        try:
            tmp = paths.child(stage, paths.token())
            tmp.write_bytes(data)
            try:
                im = open_image_safely(tmp, self.limits.max_image_pixels)
            except EngineError:
                raise EngineError("invalid_provider_response", "The AI image provider returned no usable image.",
                                  detail="ai image: decode refused") from None
            w = min(im.width, round(im.height * 9 / 16))
            h = min(im.height, round(w * 16 / 9))
            im = cover_crop(im, max(16, w), max(16, h))
            dst = paths.child(work, f"ai_{hashlib.sha256(data).hexdigest()[:16]}_{paths.token()}.jpg")
            im.save(dst, "JPEG", quality=92)  # no exif/info passed -> metadata stripped
            return dst
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _user_asset_ok(self, asset: UserAsset) -> bool:
        p = Path(asset.path)
        try:
            if not p.is_absolute() or not p.is_file() or p.is_symlink():
                return False
            if asset.kind == AssetKind.IMAGE:
                open_image_safely(p, self.limits.max_image_pixels).close()
            else:
                probe = self.ff.probe(p, MP4_FORMATS)
                if probe.duration_s <= 0 or probe.width < 16 or probe.height < 16:
                    return False
            return True
        except (EngineError, OSError):
            return False

    def _stock_client(self, req: RenderRequest, spend: SpendGuard | None):
        s = self.settings
        if s.stock_provider != "pexels" or not req.external_providers_consent or spend is None:
            return None
        if usable_secret(s.pexels_api_key) is None:
            return None
        from app.providers.net import EgressClient
        from app.providers.stock import ALLOWED_HOSTS, PexelsStock

        client = EgressClient(s, ALLOWED_HOSTS, self.egress_transport, resolver=self.egress_resolver)
        try:
            return PexelsStock(s.pexels_api_key, client, spend)
        except EngineError:
            return None

    def _stock_visual(self, stock, scene, work: Path, used_ids: set[str]) -> SceneVisual | str | None:
        from app.providers.stock import LICENSE, PROVIDER

        try:
            hits = [h for h in stock.search_photos(scene.visual_prompt) if h.provider_id not in used_ids]
            if not hits:
                return None
            hit = hits[scene.index % len(hits)]
            # Stage each download in its own fresh directory, random name, no extension.
            stage = paths.child(work, f"stage_{paths.token()}")
            stage.mkdir()
            try:
                tmp = paths.child(stage, paths.token())
                stock.download(hit, tmp, self.limits.max_bytes)
                asset = validate_media(self.ff, tmp, work, self.limits)  # same validation as uploads
            finally:
                shutil.rmtree(stage, ignore_errors=True)
            used_ids.add(hit.provider_id)
        except EngineError as exc:
            if exc.code in ("spend_limit", "consent_required"):
                return "stop"
            return "error"
        used = UsedAsset(scene_index=scene.index, source=AssetSource.STOCK, provider=PROVIDER, license=LICENSE,
                         attribution=hit.attribution[:500], source_url=hit.source_url)
        return SceneVisual("image", used, image_path=asset.path)

    # ---- scene clips --------------------------------------------------------
    def _render_clips(self, plans: list[ScenePlan], work: Path, width: int, height: int, prog: _Progress, quality) -> None:
        total_frames = sum(p.frames + p.overlap_f for p in plans)
        done = [0]
        lock = threading.Lock()

        def tick(n: int) -> None:
            with lock:
                done[0] += n
                frac = done[0] / max(1, total_frames)
            prog(0.15 + 0.57 * frac, "Rendering scenes")

        crf = "16" if quality == RenderQuality.FINAL else "19"
        workers = max(1, min(4, len(plans)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="jp-scene") as pool:
            futures = [pool.submit(self._render_clip, p, work, width, height, crf, tick, prog) for p in plans]
            errors = [f.exception() for f in futures]
        if prog.error is not None:
            raise prog.error
        for e in errors:
            if e is not None:
                if isinstance(e, (EngineError, Canceled)):
                    raise e
                raise EngineError("render_failed", "Video rendering failed.", retryable=True, detail=f"scene clip: {type(e).__name__}")

    def _encode_args(self, crf: str) -> list[str]:
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p", "-g", str(FPS),
                "-an", "-map_metadata", "-1", *self.ff.output_cap(), "-f", "mp4"]

    def _render_clip(self, plan: ScenePlan, work: Path, width: int, height: int, crf: str, tick, prog: _Progress) -> None:
        if prog.error is not None:
            return
        n = plan.frames + plan.overlap_f
        clip = paths.child(work, f"scene_{plan.index:02d}.mp4")
        vis = plan.visual
        if vis is None:
            raise EngineError("render_failed", "Video rendering failed.", retryable=True, detail="scene without visual")
        if vis.kind == "video" and vis.video_path is not None:
            vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=bicubic,"
                  f"crop={width}:{height},setsar=1,fps={FPS},format=yuv420p")
            cmd = self.ff.base() + input_args(vis.video_path, MP4_FORMATS, pre=["-stream_loop", "-1"]) + [
                "-map", "0:v:0", "-vf", vf, "-frames:v", str(n), "-r", str(FPS), *self._encode_args(crf), file_arg(clip)]
            run(cmd, timeout_s=self.ff.timeout_s, cancel_check=prog.pending)
            tick(n)
            plan.clip = clip
            return

        sw = round(width * OVERSCAN / 2) * 2
        sh = round(height * OVERSCAN / 2) * 2
        if vis.image_path is not None:
            src = cover_crop(open_image_safely(vis.image_path, self.limits.max_image_pixels), sw, sh, vis.subcrop)
        else:
            src = procedural.generate(sw, sh, list(vis.palette), vis.procedural_seed, vis.procedural_style, vis.mood)

        def feed(stdin: IO[bytes]) -> None:
            batch = 0
            for f in range(n):
                if prog.error is not None:
                    return
                box = motion_box(plan.motion, f / max(1, n - 1), sw, sh)
                frame = src.resize((width, height), Image.Resampling.BILINEAR, box=box)
                stdin.write(frame.tobytes())
                batch += 1
                if batch == 15:
                    tick(batch)
                    batch = 0
            if batch:
                tick(batch)

        cmd = self.ff.base() + input_args(
            "pipe:0", RAW_FORMATS, pre=["-pix_fmt", "rgb24", "-video_size", f"{width}x{height}", "-framerate", str(FPS)]
        ) + ["-frames:v", str(n), *self._encode_args(crf), file_arg(clip)]
        run(cmd, timeout_s=self.ff.timeout_s, feed=feed, cancel_check=prog.pending)
        plan.clip = clip

    # ---- text ---------------------------------------------------------------
    def _text_sprites(self, req: RenderRequest, plans: list[ScenePlan], work: Path, width: int, height: int,
                      warnings: list[str] | None = None):
        """Return [(sprite, start_s, end_s, fade)] ; tag spans the whole video.

        Legibility hook (creative-3, round 6): each caption is rasterized against frames sampled from the
        rendered scene clips it will cover (incl. the incoming transition), so `text.render_caption` can measure
        WCAG contrast on the real background pixels and add a backdrop / switch text colour when needed.
        Q-205 (round 9): the samples are FULL-RESOLUTION crops of exactly the caption/tag box (the layout is
        computed first), never downscaled frames, so small bright detail cannot be averaged away."""
        out = []
        tag_box = text.tag_box(req.song_title, req.artist_name, width, height)
        tag_crops: list[np.ndarray] = []
        for i, p in enumerate(plans):
            cap_box = text.caption_box(p.text, width, height) if p.text else None
            boxes = [b for b in (cap_box, tag_box) if b is not None]
            crops = self._clip_samples(p.clip, 0.0, p.frames / FPS, width, height, boxes, work)
            if tag_box is not None and crops:
                tag = crops[-1]
                tag_crops += tag[:: max(1, len(tag) // 3)]
            if cap_box is None:
                continue
            cap = crops[0] if crops else []
            prev = plans[i - 1] if i > 0 else None
            if prev is not None and prev.overlap_f > 0:  # the transition blends the previous clip's tail in
                tail = self._clip_samples(prev.clip, prev.frames / FPS, (prev.frames + prev.overlap_f) / FPS,
                                          width, height, [cap_box], work)
                cap = cap + (tail[0] if tail else [])
            spr = text.render_caption(p.text, width, height, paths.child(work, f"text_{p.index:02d}.png"),
                                      box_samples=cap or None,
                                      allow_dark_text=i < len(plans) - 1)  # the last scene fades to black
            if spr is None:
                continue
            out.append((spr, p.start_f / FPS, (p.start_f + p.frames) / FPS, True))
        tag = text.render_tag(req.song_title, req.artist_name, width, height, paths.child(work, "tag.png"),
                              box_samples=tag_crops or None)
        if tag is not None:
            total = (plans[-1].start_f + plans[-1].frames) / FPS
            out.append((tag, 0.0, total, False))
        note = legibility_warning([o[0] for o in out if o[0].contrast is not None])
        if note and warnings is not None:
            warnings.append(note)
        return out

    def _clip_samples(self, clip: Path | None, start_s: float, end_s: float, width: int, height: int,
                      boxes: list[tuple[int, int, int, int]], work: Path, max_frames: int = 8
                      ) -> list[list[np.ndarray]]:
        """For each (x, y, w, h) in `boxes`: up to `max_frames` FULL-RESOLUTION RGB crops of that box, taken
        between start_s and end_s of one of OUR scene clips (MP4 intermediate; fixed demuxer allowlist; numbers
        only in the filter). One decode per call: FFmpeg crops the union of the boxes and writes raw frames to a
        work file (too large for the capped stdout pipe); the boxes are sliced out here. Empty list on any
        failure: the caption then keeps its default stroke + shadow styling."""
        if clip is None or end_s <= start_s or not boxes:
            return []
        clamped = []
        for x, y, w, h in boxes:
            x0, y0 = max(0, min(int(x), width - 1)), max(0, min(int(y), height - 1))
            x1, y1 = max(x0 + 1, min(int(x + w), width)), max(y0 + 1, min(int(y + h), height))
            clamped.append((x0, y0, x1, y1))
        ux0, uy0 = min(b[0] for b in clamped), min(b[1] for b in clamped)
        ux1, uy1 = max(b[2] for b in clamped), max(b[3] for b in clamped)
        uw, uh = ux1 - ux0, uy1 - uy0
        dur = end_s - start_s
        rate = max(0.5, min(8.0, max_frames / dur))
        dst = paths.child(work, f"samples_{uuid.uuid4().hex}.rgb")
        cmd = self.ff.base() + input_args(clip, MP4_FORMATS, pre=["-ss", f"{start_s:.3f}", "-t", f"{dur:.3f}"]) + [
            "-map", "0:v:0", "-vf", f"fps={rate:.4f},crop={uw}:{uh}:{ux0}:{uy0}", "-frames:v", str(max_frames),
            "-f", "rawvideo", "-pix_fmt", "rgb24", file_arg(dst)]
        try:
            try:
                run(cmd, timeout_s=min(self.ff.timeout_s, 60))
                data = np.fromfile(dst, dtype=np.uint8, count=max_frames * uw * uh * 3)
            except (EngineError, OSError, ValueError):
                return []
        finally:
            dst.unlink(missing_ok=True)
        n = data.size // (uw * uh * 3)
        if not n:
            return []
        frames = data[: n * uw * uh * 3].reshape(n, uh, uw, 3)
        return [[f[y0 - uy0:y1 - uy0, x0 - ux0:x1 - ux0].copy() for f in frames] for x0, y0, x1, y1 in clamped]

    # ---- compose ------------------------------------------------------------
    def _beat_expr(self, req: RenderRequest, total: float) -> str | None:
        rel = sorted(b - req.segment_start_s for b in req.beats)
        picked: list[float] = []
        for b in rel:
            if 0.15 <= b <= total - 0.4 and (not picked or b - picked[-1] >= 0.35):
                picked.append(b)
        picked = picked[:96]
        if len(picked) < 2:
            return None
        d = 0.16
        terms = [f"between(t,{b:.3f},{b + d:.3f})*(1-(t-{b:.3f})/{d:.3f})" for b in picked]
        return "0.045*(" + "+".join(terms) + ")"

    def _compose(self, req, plans, sprites, audio: Path, total: float, dst: Path, prog: _Progress) -> None:
        cmd = self.ff.base()
        for p in plans:
            cmd += input_args(p.clip, MP4_FORMATS)
        sprite_base = len(plans)
        for spr, _s, _e, _f in sprites:
            cmd += input_args(spr.path, PNG_FORMATS, pre=["-loop", "1", "-framerate", str(FPS), "-t", f"{total:.3f}",
                                                       "-pattern_type", "none"])
        audio_idx = sprite_base + len(sprites)
        cmd += input_args(audio, WAV_FORMATS)

        g: list[str] = []
        # Normalize every clip to an identical 1/FPS timebase with frame-exact timestamps.
        for i in range(len(plans)):
            g.append(f"[{i}:v]settb=1/{FPS},setpts=N/({FPS}*TB)[c{i}]")
        cur = "[c0]"
        first = plans[0]
        if first.transition_in != TransitionIn.CUT:
            g.append(f"[c0]fade=t=in:st=0:d={min(0.3, first.frames / FPS / 3):.3f}[v0]")
            cur = "[v0]"
        for i in range(1, len(plans)):
            prev, p = plans[i - 1], plans[i]
            lbl = f"[x{i}]"
            if prev.overlap_f > 0:
                kind = "fade" if p.transition_in == TransitionIn.CROSSFADE else "fadeblack"
                g.append(f"{cur}[c{i}]xfade=transition={kind}:duration={prev.overlap_f / FPS:.4f}:"
                         f"offset={p.start_f / FPS:.4f}{lbl}")
            else:
                g.append(f"{cur}[c{i}]concat=n=2:v=1:a=0,settb=1/{FPS}{lbl}")
            cur = lbl
        post = [f"settb=1/{FPS}", f"setpts=N/({FPS}*TB)"]
        beat = self._beat_expr(req, total)
        if beat:
            post.append(f"eq=brightness='{beat}':eval=frame")
        post.append(f"fade=t=out:st={max(0.0, total - VIDEO_FADE_OUT_S):.3f}:d={VIDEO_FADE_OUT_S:.3f}")
        g.append(f"{cur}{','.join(post)}[base]")
        cur = "[base]"
        for k, (spr, s, e, fade) in enumerate(sprites):
            src = f"[{sprite_base + k}:v]"
            chain = ["format=rgba"]
            if fade:
                fin = min(0.25, (e - s) / 4)
                chain.append(f"fade=t=in:st={s:.3f}:d={fin:.3f}:alpha=1")
                chain.append(f"fade=t=out:st={max(s, e - 0.15):.3f}:d=0.150:alpha=1")
            g.append(f"{src}{','.join(chain)}[s{k}]")
            lbl = f"[o{k}]"
            g.append(f"{cur}[s{k}]overlay=x={spr.x}:y={spr.y}:format=auto:eof_action=pass:"
                     f"enable='between(t,{s:.3f},{e:.3f})'{lbl}")
            cur = lbl
        g.append(f"{cur}format=yuv420p[vout]")
        graph = ";".join(g)

        crf = "20" if req.quality == RenderQuality.FINAL else "23"
        cmd += [
            "-filter_complex", graph,
            "-map", "[vout]", "-map", f"{audio_idx}:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-r", str(FPS), "-g", str(FPS * 2),
            "-c:a", "aac", "-b:a", "192k",
            "-t", f"{total:.4f}",
            "-map_metadata", "-1", *self.ff.output_cap(), "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats",
            "-f", "mp4", file_arg(dst),
        ]

        def on_line(line: str) -> None:
            if line.startswith(("out_time_us=", "out_time_ms=")):
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    return
                prog(0.72 + 0.24 * min(1.0, us / 1e6 / max(total, 0.1)), "Encoding final video")

        run(cmd, timeout_s=self.ff.timeout_s, on_stdout_line=on_line, cancel_check=prog.pending)
        prog.check()

    # ---- verify / thumbnail --------------------------------------------------
    def _verify(self, video: Path, width: int, height: int, total: float) -> MediaProbe:
        try:
            probe = self.ff.probe(video, MP4_FORMATS)
        except EngineError:
            raise EngineError("render_failed", "The rendered video failed verification.", retryable=True, detail="probe failed") from None
        problems = []
        if probe.width != width or probe.height != height:
            problems.append("size")
        if not probe.has_audio:
            problems.append("no audio")
        if probe.video_codec != "h264":
            problems.append("codec")
        if abs(probe.duration_s - total) > DURATION_TOLERANCE_S:
            problems.append("duration")
        if problems:
            raise EngineError("render_failed", "The rendered video failed verification.", retryable=True,
                              detail="verification: " + ", ".join(problems))
        return probe

    def _thumbnail(self, video: Path, dst: Path, plans: list[ScenePlan], total: float) -> None:
        p0 = plans[0]
        t = (p0.start_f + p0.frames * 0.6) / FPS
        t = max(0.0, min(t, total - 0.1))
        cmd = self.ff.base() + input_args(video, MP4_FORMATS, pre=["-ss", f"{t:.3f}"]) + [
            "-frames:v", "1", "-q:v", "3", "-map_metadata", "-1", "-f", "image2", "-update", "1", file_arg(dst)]
        run(cmd, timeout_s=60)
        if not dst.is_file() or dst.stat().st_size == 0:
            raise EngineError("render_failed", "Thumbnail generation failed.", retryable=True, detail="empty thumbnail")

