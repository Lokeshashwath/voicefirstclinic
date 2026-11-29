"use client";

import { useEffect, useRef } from "react";

/** A key ("l", "shift+e", "?", "Enter", "Escape") mapped to what it does. Return false when there was nothing
 * to do, so another screen part listening for the same key (e.g. Escape) still gets it. */
export type ShortcutMap = Record<string, (event: KeyboardEvent) => boolean | void>;

/** True while the person is typing in a field: single-letter shortcuts must not fire there. */
export function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable);
}

/** "l" for L, "shift+e" for Shift+E, "?" for ?, otherwise the key's name ("Enter", "Escape"). */
export function shortcutKey(event: Pick<KeyboardEvent, "key" | "shiftKey">): string {
  const { key } = event;
  if (key.length !== 1) return key;
  const lower = key.toLowerCase();
  return event.shiftKey && /[a-z]/.test(lower) ? `shift+${lower}` : lower;
}

/**
 * Single-key shortcuts for a screen. They never fire while typing in a field (Escape does, to leave the field),
 * with Ctrl/Alt/Cmd held (browser shortcuts stay untouched), or on key repeat.
 */
export function useShortcuts(map: ShortcutMap, enabled = true): void {
  const current = useRef(map);
  useEffect(() => {
    current.current = map;
  });
  useEffect(() => {
    if (!enabled) return;
    function onKey(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey || event.altKey || event.repeat || event.defaultPrevented) return;
      const key = shortcutKey(event);
      if (isTyping(event.target) && key !== "Escape") return;
      const action = current.current[key];
      if (!action) return;
      if (action(event) !== false) event.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);
}
