"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  IDLE_STATE,
  SegmentPlaybackController,
  TRACK_PLAYBACK_ID,
  type PlaybackErrorKind,
  type PlaybackSegment,
  type PlaybackState,
} from "@/lib/segmentPlayback";

/** Position-only UI updates are limited to ~30 per second; the end-of-excerpt check still runs every frame. */
const POSITION_UI_INTERVAL_MS = 33;

function onlyPositionChanged(a: PlaybackState, b: PlaybackState): boolean {
  return a.activeId === b.activeId && a.status === b.status && a.start === b.start && a.end === b.end;
}

/**
 * Binds a {@link SegmentPlaybackController} to ONE shared `<audio>` element (pass `bindAudio` as its `ref`).
 * Drives the end-of-excerpt check with `requestAnimationFrame` while playing, with `timeupdate` as fallback
 * (background tabs throttle animation frames) and a controller-owned `setTimeout` for the remaining excerpt
 * time, which keeps the stop tight while the page is hidden. Stops on unmount and when the active excerpt's
 * bounds change.
 */
export function useSegmentPlayback({
  segments,
  onError,
}: {
  /** Current (draft) bounds of every excerpt; editing the playing excerpt's bounds stops it. */
  segments: readonly PlaybackSegment[];
  onError: (kind: PlaybackErrorKind) => void;
}) {
  const [audio, setAudio] = useState<HTMLAudioElement | null>(null);
  const [state, setState] = useState<PlaybackState>(IDLE_STATE);
  const controller = useRef<SegmentPlaybackController | null>(null);
  const onErrorRef = useRef(onError);
  const lastEmit = useRef({ at: 0, state: IDLE_STATE });

  useEffect(() => {
    onErrorRef.current = onError;
  }, [onError]);

  useEffect(() => {
    if (!audio) return;
    const c = new SegmentPlaybackController(audio, {
      onChange: (next) => {
        const now = performance.now();
        const prev = lastEmit.current;
        if (onlyPositionChanged(prev.state, next) && now - prev.at < POSITION_UI_INTERVAL_MS) return;
        lastEmit.current = { at: now, state: next };
        setState(next);
      },
      onError: (kind) => onErrorRef.current(kind),
    });
    controller.current = c;
    const onTime = () => c.tick();
    const onPause = () => c.handleMediaPause();
    const onPlay = () => c.handleMediaPlay();
    const onEnded = () => c.handleEnded();
    const onMediaError = () => c.handleMediaError(audio.error);
    // Timing anchor changed: re-arm the stop timer that keeps the stop tight while the tab is hidden.
    const onRearm = () => c.rearm();
    const rearmEvents = ["seeked", "ratechange", "playing"] as const;
    for (const ev of rearmEvents) audio.addEventListener(ev, onRearm);
    audio.addEventListener("timeupdate", onTime);
    audio.addEventListener("pause", onPause);
    audio.addEventListener("play", onPlay);
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("error", onMediaError);
    return () => {
      c.stop();
      audio.removeEventListener("timeupdate", onTime);
      audio.removeEventListener("pause", onPause);
      audio.removeEventListener("play", onPlay);
      audio.removeEventListener("ended", onEnded);
      audio.removeEventListener("error", onMediaError);
      for (const ev of rearmEvents) audio.removeEventListener(ev, onRearm);
      if (controller.current === c) controller.current = null;
    };
  }, [audio]);

  // Frame-accurate boundary check while something plays.
  const playing = state.status === "playing";
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    const loop = () => {
      controller.current?.tick();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  useEffect(() => {
    controller.current?.sync(segments);
  }, [segments]);

  const toggle = useCallback((seg: PlaybackSegment) => {
    void controller.current?.toggle(seg);
  }, []);

  /** Plays the whole track from `from` (the waveform cursor) through the same controller. */
  const toggleTrack = useCallback((from: number, end: number) => {
    void controller.current?.toggle({ id: TRACK_PLAYBACK_ID, start: from, end });
  }, []);

  const stop = useCallback(() => controller.current?.stop(), []);

  /** Stops playback and moves the media position (waveform click outside an excerpt). */
  const seek = useCallback((t: number) => controller.current?.seek(t), []);

  return { bindAudio: setAudio, ready: audio !== null, state, toggle, toggleTrack, stop, seek };
}
