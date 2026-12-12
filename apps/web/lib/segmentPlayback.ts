/**
 * Per-excerpt playback controller (pure, framework-free, unit-tested in `tests/segmentPlayback.test.ts`).
 *
 * One shared media element plays one excerpt at a time. Playback starts at the excerpt's `start`, stops by
 * itself at `end` (the caller drives `tick()` from `requestAnimationFrame` and from `timeupdate` as a fallback;
 * on stop `currentTime` is clamped back to `end`), pausing keeps the position inside the excerpt, and playing
 * a finished excerpt restarts it from `start`.
 *
 * Animation frames stop while the page is hidden and `timeupdate` only fires every ~250 ms, so the controller
 * also keeps ONE timer scheduled for the remaining excerpt time (`(end - currentTime) / playbackRate`). It is
 * re-armed whenever the timing anchor changes (play, resume, seek, rate change, recovery from a stall, via
 * `rearm()`), cleared whenever playback leaves the "playing" state, and simply re-armed if it fires early.
 *
 * The media is an abstract interface so the state machine can run without a browser; an `HTMLAudioElement`
 * satisfies it directly.
 */

export interface PlaybackMedia {
  currentTime: number;
  readonly paused: boolean;
  readonly duration: number;
  /** Optional; `HTMLMediaElement.playbackRate`. Treated as 1 when missing or not a positive finite number. */
  readonly playbackRate?: number;
  play(): Promise<void> | void;
  pause(): void;
}

export interface PlaybackSegment {
  id: string;
  start: number;
  end: number;
}

export type PlaybackStatus = "idle" | "playing" | "paused";

export interface PlaybackState {
  /** Excerpt that is playing or paused; null when idle. */
  activeId: string | null;
  status: PlaybackStatus;
  /** Bounds of the active excerpt (null when idle). */
  start: number | null;
  end: number | null;
  /** Media position inside the active excerpt, clamped to [start, end]; null when idle. */
  position: number | null;
}

export type PlaybackErrorKind = "blocked" | "failed";

export interface PlaybackCallbacks {
  onChange?: (state: PlaybackState) => void;
  onError?: (kind: PlaybackErrorKind, error: unknown) => void;
}

/** Minimal timer API (the browser's `setTimeout`/`clearTimeout`); injectable for tests. */
export interface PlaybackScheduler {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}

const defaultScheduler: PlaybackScheduler = {
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (h) => globalThis.clearTimeout(h as ReturnType<typeof globalThis.setTimeout>),
};

/** Lower bound for the stop timer so a stalled or early-firing timer can never busy-loop. */
export const MIN_STOP_TIMER_MS = 4;

/** Id used for "play the whole track from the cursor" through the same controller. */
export const TRACK_PLAYBACK_ID = "__track__";

export const IDLE_STATE: PlaybackState = Object.freeze({
  activeId: null,
  status: "idle",
  start: null,
  end: null,
  position: null,
}) as PlaybackState;

/** Position this close to `end` counts as "reached the end" (floating point slack). */
const END_EPSILON_S = 0.002;
/** A paused position this close to `end` resumes from `start` instead (nothing audible would be left). */
const RESUME_MIN_REMAINING_S = 0.05;

function errorName(e: unknown): string {
  return typeof e === "object" && e !== null && "name" in e ? String((e as { name: unknown }).name) : "";
}

export function clampToSegment(t: number, start: number, end: number): number {
  if (!Number.isFinite(t)) return start;
  return Math.min(end, Math.max(start, t));
}

/** Validates excerpt bounds against the media duration (when known). Returns null for unusable bounds. */
export function normalizeSegment(seg: PlaybackSegment, mediaDuration: number): PlaybackSegment | null {
  if (!Number.isFinite(seg.start) || !Number.isFinite(seg.end)) return null;
  const start = Math.max(0, seg.start);
  const end = Number.isFinite(mediaDuration) && mediaDuration > 0 ? Math.min(seg.end, mediaDuration) : seg.end;
  if (end - start <= END_EPSILON_S) return null;
  return { id: seg.id, start, end };
}

export class SegmentPlaybackController {
  private state: PlaybackState = IDLE_STATE;
  /** Incremented on every play request so a stale `play()` rejection can be ignored. */
  private request = 0;
  /** Pending stop timer (see the module comment); null when none is scheduled. */
  private stopTimer: unknown = null;

  constructor(
    private readonly media: PlaybackMedia,
    private readonly callbacks: PlaybackCallbacks = {},
    private readonly scheduler: PlaybackScheduler = defaultScheduler,
  ) {}

  /** True while a stop timer is scheduled (for tests and diagnostics). */
  hasStopTimer(): boolean {
    return this.stopTimer !== null;
  }

  /**
   * Re-schedules the stop timer for the remaining excerpt time. Call it when the media's timing anchor changes
   * (`seeked`, `ratechange`, `playing` after a stall); it is a no-op unless an excerpt is playing.
   */
  rearm(): void {
    this.clearStopTimer();
    const s = this.state;
    if (s.status !== "playing" || s.end == null) return;
    const t = this.media.currentTime;
    const rate = this.media.playbackRate;
    const r = typeof rate === "number" && Number.isFinite(rate) && rate > 0 ? rate : 1;
    const remaining = Number.isFinite(t) ? (s.end - t) / r : s.end - (s.start ?? 0);
    const ms = Math.max(MIN_STOP_TIMER_MS, Math.ceil(remaining * 1000));
    this.stopTimer = this.scheduler.setTimeout(() => {
      this.stopTimer = null;
      this.tick();
      // Fired before the media clock reached `end` (timer jitter, buffering): schedule the rest.
      if (this.state.status === "playing") this.rearm();
    }, ms);
  }

  getState(): PlaybackState {
    return this.state;
  }

  isActive(id: string): boolean {
    return this.state.activeId === id;
  }

  isPlaying(id?: string): boolean {
    return this.state.status === "playing" && (id === undefined || this.state.activeId === id);
  }

  /** Play/pause toggle for one excerpt (what a card button or a waveform region click does). */
  toggle(seg: PlaybackSegment): Promise<void> {
    if (this.isPlaying(seg.id)) {
      this.pause();
      return Promise.resolve();
    }
    return this.play(seg);
  }

  /**
   * Plays `seg`. Resumes if it is the paused active excerpt and the position is still inside it; otherwise
   * stops whatever was playing and starts from `seg.start`.
   */
  play(seg: PlaybackSegment): Promise<void> {
    const norm = normalizeSegment(seg, this.media.duration);
    if (!norm) return Promise.resolve();
    const s = this.state;
    const sameBounds = s.activeId === norm.id && s.start === norm.start && s.end === norm.end;
    let from = norm.start;
    if (sameBounds && s.status === "paused") {
      const t = this.media.currentTime;
      if (Number.isFinite(t) && t >= norm.start && t < norm.end - RESUME_MIN_REMAINING_S) from = t;
    } else if (sameBounds && s.status === "playing") {
      return Promise.resolve();
    }
    if (!this.media.paused) this.media.pause();
    if (this.media.currentTime !== from) this.media.currentTime = from;
    this.set({ activeId: norm.id, status: "playing", start: norm.start, end: norm.end, position: from });
    this.rearm();
    return this.startMedia();
  }

  /** Pauses inside the excerpt; the next `play()` of the same excerpt resumes from here. */
  pause(): void {
    if (this.state.status !== "playing") return;
    this.request++;
    this.media.pause();
    this.set({ ...this.state, status: "paused", position: this.position() });
  }

  /** Stops and forgets the active excerpt (progress resets). Used for unmount, edits, deletes, seeks. */
  stop(): void {
    if (this.state.status === "idle") return;
    this.request++;
    if (!this.media.paused) this.media.pause();
    this.set(IDLE_STATE);
  }

  /** Stops playback and moves the media position (a waveform click outside the excerpts). */
  seek(t: number): void {
    this.stop();
    if (!Number.isFinite(t)) return;
    const d = this.media.duration;
    this.media.currentTime = Math.max(0, Number.isFinite(d) && d > 0 ? Math.min(t, d) : t);
  }

  /**
   * Boundary check, called every animation frame while playing and on `timeupdate`. Stops at `end`
   * (clamping `currentTime` to it) and reports the current position otherwise.
   */
  tick(): void {
    const s = this.state;
    if (s.status !== "playing" || s.start == null || s.end == null) return;
    const t = this.media.currentTime;
    if (Number.isFinite(t) && t >= s.end - END_EPSILON_S) {
      this.finish();
      return;
    }
    const pos = this.position();
    if (pos !== s.position) this.set({ ...s, position: pos });
  }

  /** The media fired `ended` (excerpt reaches the end of the track). */
  handleEnded(): void {
    if (this.state.status === "playing") this.finish();
  }

  /** The media fired `pause`. Only an external pause (media keys, OS) changes state. */
  handleMediaPause(): void {
    if (this.state.status === "playing" && this.media.paused) {
      const t = this.media.currentTime;
      if (this.state.end != null && Number.isFinite(t) && t >= this.state.end - END_EPSILON_S) this.finish();
      else this.set({ ...this.state, status: "paused", position: this.position() });
    }
  }

  /** The media fired `play` without us asking (media keys): keep the UI honest. */
  handleMediaPlay(): void {
    if (this.state.status === "paused" && !this.media.paused) {
      this.set({ ...this.state, status: "playing" });
      this.rearm();
    }
    else if (this.state.status === "idle" && !this.media.paused) this.media.pause();
  }

  /** The media failed to load or decode. */
  handleMediaError(error: unknown): void {
    const wasActive = this.state.status !== "idle";
    this.stop();
    if (wasActive) this.callbacks.onError?.("failed", error);
  }

  /**
   * Called whenever the excerpt list or its (draft) bounds change. Changing the bounds of the active excerpt,
   * or deleting it, stops playback. Whole-track playback (`TRACK_PLAYBACK_ID`) is not affected.
   */
  sync(segments: readonly PlaybackSegment[]): void {
    const s = this.state;
    if (s.status === "idle" || s.activeId === TRACK_PLAYBACK_ID) return;
    const seg = segments.find((x) => x.id === s.activeId);
    if (!seg) {
      this.stop();
      return;
    }
    const norm = normalizeSegment(seg, this.media.duration);
    if (!norm || norm.start !== s.start || norm.end !== s.end) this.stop();
  }

  private finish(): void {
    const end = this.state.end;
    this.request++;
    if (!this.media.paused) this.media.pause();
    if (end != null && this.media.currentTime !== end) this.media.currentTime = end;
    this.set(IDLE_STATE);
  }

  private position(): number | null {
    const s = this.state;
    if (s.start == null || s.end == null) return null;
    return clampToSegment(this.media.currentTime, s.start, s.end);
  }

  private startMedia(): Promise<void> {
    const req = ++this.request;
    let result: Promise<void> | void;
    try {
      result = this.media.play();
    } catch (e) {
      this.onPlayRejected(req, e);
      return Promise.resolve();
    }
    if (!result || typeof result.then !== "function") return Promise.resolve();
    return result.then(
      () => undefined,
      (e: unknown) => this.onPlayRejected(req, e),
    );
  }

  private onPlayRejected(req: number, e: unknown): void {
    // A newer request (pause, stop, another excerpt) superseded this one: its AbortError is expected.
    if (req !== this.request) return;
    if (errorName(e) === "AbortError") return;
    if (this.state.status === "playing") this.set(IDLE_STATE);
    this.callbacks.onError?.(errorName(e) === "NotAllowedError" ? "blocked" : "failed", e);
  }

  private clearStopTimer(): void {
    if (this.stopTimer === null) return;
    this.scheduler.clearTimeout(this.stopTimer);
    this.stopTimer = null;
  }

  private set(next: PlaybackState): void {
    if (next.status !== "playing") this.clearStopTimer();
    this.state = next;
    this.callbacks.onChange?.(next);
  }
}

/** Progress of the active excerpt, for a card: elapsed seconds, excerpt length and 0..1 fraction. */
export function excerptProgress(
  state: PlaybackState,
  id: string,
  start: number,
  end: number,
): { elapsed: number; length: number; fraction: number } {
  const length = Math.max(0, end - start);
  if (state.activeId !== id || state.position == null || length === 0) return { elapsed: 0, length, fraction: 0 };
  const elapsed = clampToSegment(state.position, start, end) - start;
  return { elapsed, length, fraction: elapsed / length };
}
