"use client";

import { useCallback, useEffect, useState } from "react";

import { authorizedFetch } from "@/lib/api/client";

/**
 * Plays translated speech one clip at a time (never overlapping), so the listener hears turns in order.
 * Clips are fetched with the in-memory token and played from object URLs (revoked after use).
 */
class AudioQueue {
  private queue: string[] = [];
  private current: HTMLAudioElement | null = null;

  constructor(
    private readonly onPlaying: (url: string | null) => void,
    private readonly onError: (message: string | null) => void,
  ) {}

  enqueue(url: string): void {
    this.queue.push(url);
    void this.playNext();
  }

  stop(): void {
    this.queue = [];
    this.current?.pause();
    this.current = null;
    this.onPlaying(null);
  }

  private async playNext(): Promise<void> {
    if (this.current && !this.current.paused) return;
    const next = this.queue.shift();
    if (!next) {
      this.onPlaying(null);
      return;
    }
    this.onPlaying(next);
    try {
      const res = await authorizedFetch(next);
      if (!res.ok) throw new Error(String(res.status));
      const objectUrl = URL.createObjectURL(await res.blob());
      const el = new Audio(objectUrl);
      this.current = el;
      el.onended = () => {
        URL.revokeObjectURL(objectUrl);
        this.current = null;
        void this.playNext();
      };
      await el.play();
      this.onError(null);
    } catch {
      this.onError("Could not play the spoken translation. The text is shown on screen.");
      this.current = null;
      void this.playNext();
    }
  }
}

export function useAudioQueue() {
  const [playing, setPlaying] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [queue] = useState(() => new AudioQueue(setPlaying, setError));
  useEffect(() => () => queue.stop(), [queue]);
  // Stable callbacks: consumers put them in effect dependencies.
  const enqueue = useCallback((url: string) => queue.enqueue(url), [queue]);
  const stop = useCallback(() => queue.stop(), [queue]);
  return { enqueue, stop, playing, error };
}
