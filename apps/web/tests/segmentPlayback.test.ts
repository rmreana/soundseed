import { describe, expect, it, vi } from "vitest";
import {
  excerptProgress,
  IDLE_STATE,
  MIN_STOP_TIMER_MS,
  SegmentPlaybackController,
  TRACK_PLAYBACK_ID,
  type PlaybackMedia,
  type PlaybackScheduler,
  type PlaybackState,
} from "@/lib/segmentPlayback";

/** Minimal fake of an HTMLMediaElement: time only moves when the test advances it. */
class FakeMedia implements PlaybackMedia {
  currentTime = 0;
  paused = true;
  duration: number;
  playbackRate = 1;
  playImpl: () => Promise<void> = () => Promise.resolve();
  plays = 0;
  pauses = 0;
  constructor(duration = 60) {
    this.duration = duration;
  }
  play(): Promise<void> {
    this.plays++;
    this.paused = false;
    return this.playImpl();
  }
  pause(): void {
    this.pauses++;
    this.paused = true;
  }
  /** Simulates playback progressing by `dt` seconds (stops at the track end like a real element). */
  advance(dt: number) {
    if (this.paused) return;
    this.currentTime = Math.min(this.duration, this.currentTime + dt * this.playbackRate);
    if (this.currentTime >= this.duration) this.paused = true;
  }
}

/**
 * Virtual clock with setTimeout semantics. `advance(ms)` moves wall time in 1 ms steps, advancing the media
 * with it (a hidden tab: no animation frames, no tick() calls) and firing due timers.
 */
class FakeScheduler implements PlaybackScheduler {
  now = 0;
  private next = 1;
  timers = new Map<number, { at: number; fn: () => void }>();
  delays: number[] = [];
  constructor(private readonly media?: FakeMedia) {}
  setTimeout(fn: () => void, ms: number): unknown {
    const id = this.next++;
    this.delays.push(ms);
    this.timers.set(id, { at: this.now + Math.max(0, ms), fn });
    return id;
  }
  clearTimeout(handle: unknown): void {
    this.timers.delete(handle as number);
  }
  get pending(): number {
    return this.timers.size;
  }
  advance(ms: number) {
    for (let i = 0; i < ms; i++) {
      this.now += 1;
      this.media?.advance(0.001);
      for (const [id, t] of [...this.timers]) {
        if (t.at <= this.now) {
          this.timers.delete(id);
          t.fn();
        }
      }
    }
  }
}

function setup(duration = 60) {
  const media = new FakeMedia(duration);
  const states: PlaybackState[] = [];
  const onError = vi.fn();
  const sched = new FakeScheduler(media);
  const c = new SegmentPlaybackController(media, { onChange: (s) => states.push(s), onError }, sched);
  return { media, c, states, onError, sched };
}

/** Advances like a 60 fps requestAnimationFrame loop, calling tick() each frame. */
function runFrames(media: FakeMedia, c: SegmentPlaybackController, seconds: number) {
  const frame = 1 / 60;
  for (let t = 0; t < seconds; t += frame) {
    media.advance(frame);
    c.tick();
  }
}

const A = { id: "a", start: 10, end: 26 };
const B = { id: "b", start: 30, end: 45 };

describe("SegmentPlaybackController", () => {
  it("starts at the excerpt start", async () => {
    const { media, c } = setup();
    media.currentTime = 3;
    await c.play(A);
    expect(media.currentTime).toBe(10);
    expect(media.paused).toBe(false);
    expect(c.getState()).toMatchObject({ activeId: "a", status: "playing", start: 10, end: 26, position: 10 });
  });

  it("stops at the excerpt end and clamps currentTime to end", async () => {
    const { media, c } = setup();
    await c.play(A);
    runFrames(media, c, 20);
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(26);
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("never overshoots by more than one frame when driven by animation frames", async () => {
    const { media, c } = setup();
    await c.play(A);
    let maxSeen = 0;
    const frame = 1 / 60;
    for (let i = 0; i < 2000 && !media.paused; i++) {
      media.advance(frame);
      maxSeen = Math.max(maxSeen, media.currentTime);
      c.tick();
    }
    expect(maxSeen - 26).toBeLessThanOrEqual(frame + 1e-9);
    expect(media.currentTime).toBe(26);
  });

  it("stops on a late timeupdate past the end", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(16.4); // background tab: only a late timeupdate arrives at 26.4 s
    c.tick();
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(26);
    expect(c.getState().status).toBe("idle");
  });

  it("reports the position while playing", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(7);
    c.tick();
    expect(c.getState().position).toBeCloseTo(17);
    expect(excerptProgress(c.getState(), "a", 10, 26)).toEqual({ elapsed: 7, length: 16, fraction: 7 / 16 });
    expect(excerptProgress(c.getState(), "b", 30, 45).elapsed).toBe(0);
  });

  it("pauses and resumes inside the excerpt", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(5);
    c.tick();
    c.pause();
    expect(media.paused).toBe(true);
    expect(c.getState()).toMatchObject({ activeId: "a", status: "paused", position: 15 });
    await c.toggle(A);
    expect(media.currentTime).toBe(15);
    expect(c.getState().status).toBe("playing");
    runFrames(media, c, 12);
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(26);
  });

  it("toggle pauses a playing excerpt", async () => {
    const { media, c } = setup();
    await c.toggle(A);
    await c.toggle(A);
    expect(media.paused).toBe(true);
    expect(c.getState().status).toBe("paused");
  });

  it("restarts from start after it finished", async () => {
    const { media, c } = setup();
    await c.play(A);
    runFrames(media, c, 17);
    expect(c.getState().status).toBe("idle");
    await c.toggle(A);
    expect(media.currentTime).toBe(10);
    expect(c.getState()).toMatchObject({ activeId: "a", status: "playing", position: 10 });
  });

  it("plays only one excerpt at a time", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(3);
    await c.play(B);
    expect(c.getState()).toMatchObject({ activeId: "b", status: "playing", start: 30, end: 45 });
    expect(media.currentTime).toBe(30);
    expect(c.isPlaying("a")).toBe(false);
    runFrames(media, c, 16);
    expect(media.currentTime).toBe(45);
    expect(media.paused).toBe(true);
  });

  it("a paused excerpt does not resume when another one is started", async () => {
    const { media, c } = setup();
    await c.play(A);
    c.pause();
    await c.play(B);
    expect(c.isActive("a")).toBe(false);
    expect(media.currentTime).toBe(30);
  });

  it("stops when the playing excerpt's boundaries change", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(2);
    c.sync([A, B]); // unchanged: keeps playing
    expect(c.getState().status).toBe("playing");
    c.sync([{ ...A, end: 24.9 }, B]);
    expect(media.paused).toBe(true);
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("stops when the playing excerpt is deleted, ignores edits of other excerpts", async () => {
    const { media, c } = setup();
    await c.play(A);
    c.sync([A, { ...B, start: 31 }]);
    expect(c.getState().status).toBe("playing");
    c.sync([B]);
    expect(media.paused).toBe(true);
    expect(c.getState().status).toBe("idle");
  });

  it("whole-track playback is not stopped by excerpt sync", async () => {
    const { c } = setup();
    await c.play({ id: TRACK_PLAYBACK_ID, start: 5, end: 60 });
    c.sync([A, B]);
    expect(c.getState().activeId).toBe(TRACK_PLAYBACK_ID);
  });

  it("handles a very short (5 s) excerpt", async () => {
    const { media, c } = setup();
    await c.play({ id: "s", start: 40, end: 45 });
    runFrames(media, c, 4.9);
    expect(c.getState().status).toBe("playing");
    runFrames(media, c, 0.2);
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(45);
  });

  it("handles an excerpt that ends at the track end (ended event)", async () => {
    const { media, c } = setup(60);
    await c.play({ id: "z", start: 45, end: 60 });
    media.advance(16); // element stops itself at 60 and fires `pause` then `ended`
    c.handleMediaPause();
    c.handleEnded();
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(media.currentTime).toBe(60);
    await c.toggle({ id: "z", start: 45, end: 60 });
    expect(media.currentTime).toBe(45);
  });

  it("clamps an excerpt end beyond the media duration", async () => {
    const { media, c } = setup(50);
    await c.play({ id: "z", start: 40, end: 52 });
    expect(c.getState().end).toBe(50);
    runFrames(media, c, 11);
    expect(c.getState().status).toBe("idle");
    expect(media.currentTime).toBe(50);
  });

  it("an external pause (media keys) becomes 'paused', our own pause event does not stop a new excerpt", async () => {
    const { media, c } = setup();
    await c.play(A);
    await c.play(B); // our pause() of A queues a `pause` event that arrives now, while B plays
    c.handleMediaPause();
    expect(c.getState()).toMatchObject({ activeId: "b", status: "playing" });
    media.pause(); // external
    c.handleMediaPause();
    expect(c.getState()).toMatchObject({ activeId: "b", status: "paused" });
  });

  it("reports blocked playback and returns to idle", async () => {
    const { media, c, onError } = setup();
    media.playImpl = () => Promise.reject(Object.assign(new Error("blocked"), { name: "NotAllowedError" }));
    await c.play(A);
    expect(onError).toHaveBeenCalledWith("blocked", expect.anything());
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("ignores the AbortError of a superseded play() request", async () => {
    const { media, c, onError } = setup();
    let rejectFirst: (e: unknown) => void = () => {};
    media.playImpl = () => new Promise<void>((_, rej) => (rejectFirst = rej));
    const first = c.play(A);
    media.playImpl = () => Promise.resolve();
    await c.play(B);
    rejectFirst(Object.assign(new Error("interrupted"), { name: "AbortError" }));
    await first;
    expect(onError).not.toHaveBeenCalled();
    expect(c.getState()).toMatchObject({ activeId: "b", status: "playing" });
  });

  it("reports a media load error while active and stops", async () => {
    const { c, onError } = setup();
    await c.play(A);
    c.handleMediaError(new Error("decode"));
    expect(onError).toHaveBeenCalledWith("failed", expect.anything());
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("stop() resets progress", async () => {
    const { media, c } = setup();
    await c.play(A);
    media.advance(4);
    c.tick();
    c.stop();
    expect(media.paused).toBe(true);
    expect(excerptProgress(c.getState(), "a", 10, 26).elapsed).toBe(0);
  });

  it("seek() stops playback and moves the position within the track", async () => {
    const { media, c } = setup(60);
    await c.play(A);
    c.seek(42);
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(42);
    expect(c.getState()).toEqual(IDLE_STATE);
    c.seek(99);
    expect(media.currentTime).toBe(60);
  });

  it("ignores invalid bounds", async () => {
    const { media, c } = setup();
    await c.play({ id: "x", start: Number.NaN, end: 5 });
    await c.play({ id: "y", start: 10, end: 10 });
    expect(media.plays).toBe(0);
    expect(c.getState()).toEqual(IDLE_STATE);
  });
});

describe("SegmentPlaybackController stop timer (hidden tab: no animation frames)", () => {
  it("stops at end from the timer alone, without tick() calls", async () => {
    const { media, c, sched } = setup();
    await c.play(A);
    expect(c.hasStopTimer()).toBe(true);
    expect(sched.delays.at(-1)).toBe(16_000);
    sched.advance(15_990);
    expect(c.getState().status).toBe("playing");
    sched.advance(20);
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(media.paused).toBe(true);
    expect(media.currentTime).toBe(26);
    expect(c.hasStopTimer()).toBe(false);
    expect(sched.pending).toBe(0);
  });

  it("pauses the media within a few ms of end (no frames, no timeupdate)", async () => {
    const { media, c, sched } = setup();
    let pausedAt = -1;
    const origPause = media.pause.bind(media);
    media.pause = () => {
      if (pausedAt < 0 && !media.paused) pausedAt = media.currentTime;
      origPause();
    };
    await c.play(B);
    sched.advance(16_000);
    expect(pausedAt).toBeGreaterThanOrEqual(B.end - 0.002);
    expect(pausedAt - B.end).toBeLessThan(0.005);
  });

  it("re-arms if the timer fires before the media clock reaches end (jitter / buffering)", async () => {
    const { media, c, sched } = setup();
    await c.play(A);
    // Media stalls for 500 ms: the timer fires early relative to the media clock.
    const realAdvance = media.advance.bind(media);
    let stalled = 500;
    media.advance = (dt: number) => {
      if (stalled > 0) {
        stalled--;
        return;
      }
      realAdvance(dt);
    };
    sched.advance(16_000);
    expect(c.getState().status).toBe("playing");
    expect(c.hasStopTimer()).toBe(true);
    sched.advance(510);
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(media.currentTime).toBe(26);
    // Every re-arm respects the lower bound (no busy loop).
    expect(Math.min(...sched.delays)).toBeGreaterThanOrEqual(MIN_STOP_TIMER_MS);
  });

  it("pause clears the timer and resume re-arms it for the remaining time", async () => {
    const { c, sched } = setup();
    await c.play(A);
    sched.advance(4_000);
    c.pause();
    expect(c.hasStopTimer()).toBe(false);
    expect(sched.pending).toBe(0);
    sched.advance(30_000); // paused: nothing fires, nothing moves
    expect(c.getState().status).toBe("paused");
    await c.play(A);
    expect(c.hasStopTimer()).toBe(true);
    expect(Math.abs(sched.delays.at(-1)! - 12_000)).toBeLessThanOrEqual(1);
    sched.advance(12_005);
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("an external resume (media keys) re-arms the timer", async () => {
    const { media, c, sched } = setup();
    await c.play(A);
    sched.advance(1_000);
    media.pause();
    c.handleMediaPause();
    expect(c.hasStopTimer()).toBe(false);
    void media.play();
    c.handleMediaPlay();
    expect(c.getState().status).toBe("playing");
    expect(Math.abs(sched.delays.at(-1)! - 15_000)).toBeLessThanOrEqual(1);
    sched.advance(15_005);
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("rearm() after a rate change schedules (end - t) / rate", async () => {
    const { media, c, sched } = setup();
    await c.play(A);
    sched.advance(2_000);
    media.playbackRate = 2;
    c.rearm();
    expect(sched.pending).toBe(1);
    expect(Math.abs(sched.delays.at(-1)! - 7_000)).toBeLessThanOrEqual(1);
    sched.advance(7_005);
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(media.currentTime).toBe(26);
  });

  it("rearm() after an external seek inside the excerpt uses the new position", async () => {
    const { media, c, sched } = setup();
    await c.play(A);
    media.currentTime = 20; // e.g. media-session seek
    c.rearm();
    expect(sched.pending).toBe(1);
    expect(sched.delays.at(-1)).toBe(6_000);
    sched.advance(6_005);
    expect(c.getState()).toEqual(IDLE_STATE);
  });

  it("stop, seek, sync-edit and switching excerpts leave at most one timer, none when idle", async () => {
    const { c, sched } = setup();
    await c.play(A);
    await c.play(B);
    expect(sched.pending).toBe(1);
    expect(sched.delays.at(-1)).toBe(15_000);
    c.seek(5);
    expect(sched.pending).toBe(0);
    await c.play(A);
    c.sync([{ ...A, end: 24 }]);
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(sched.pending).toBe(0);
    await c.play(A);
    c.stop();
    expect(sched.pending).toBe(0);
    c.rearm(); // idle: no-op
    expect(sched.pending).toBe(0);
  });

  it("a rejected play() clears the timer", async () => {
    const { media, c, sched, onError } = setup();
    media.playImpl = () => Promise.reject(Object.assign(new Error("x"), { name: "NotAllowedError" }));
    await c.play(A);
    expect(onError).toHaveBeenCalledWith("blocked", expect.anything());
    expect(sched.pending).toBe(0);
  });

  it("whole-track playback gets the same timer", async () => {
    const { media, c, sched } = setup(40);
    await c.play({ id: TRACK_PLAYBACK_ID, start: 35, end: 40 });
    expect(sched.delays.at(-1)).toBe(5_000);
    sched.advance(5_005);
    expect(c.getState()).toEqual(IDLE_STATE);
    expect(media.paused).toBe(true);
  });
});
