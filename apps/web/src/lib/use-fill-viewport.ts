"use client";

import { useEffect, useState } from "react";

/**
 * Height that makes an element fill the window from where it starts down to the bottom (minus a gap), so a
 * screen can keep its controls in view and scroll only one inner part. Recomputed when the window or the page
 * above it changes size. Returns undefined below `minWidth` (stacked mobile layouts keep normal page scroll).
 *
 * Pass the element itself (from a callback ref: `const [el, setEl] = useState<HTMLElement | null>(null)`),
 * so an element that appears after loading is measured too.
 */
export function useFillViewport(
  el: HTMLElement | null,
  { gap = 2, min = 420, minWidth = 0 }: { gap?: number; min?: number; minWidth?: number } = {},
): number | undefined {
  const [height, setHeight] = useState<number | undefined>(undefined);
  useEffect(() => {
    if (!el) return;
    const node = el;
    function measure() {
      if (minWidth && window.innerWidth < minWidth) {
        setHeight(undefined);
        return;
      }
      const top = node.getBoundingClientRect().top + window.scrollY; // where it starts on the page
      // The bottom padding, borders and margins around it (the layout's own spacing) must fit too. Not the page
      // height: a layout stretched to the screen would count its own empty space.
      // So must whatever comes after it in the page (a footer line under the main area).
      let below = 0;
      for (let cur: HTMLElement | null = node; cur && cur !== document.body; cur = cur.parentElement) {
        const style = getComputedStyle(cur);
        below += parseFloat(style.marginBottom) || 0;
        if (cur !== node) below += (parseFloat(style.paddingBottom) || 0) + (parseFloat(style.borderBottomWidth) || 0);
        const column = cur.parentElement ? getComputedStyle(cur.parentElement).flexDirection === "column" : false;
        const stacked = column || (cur.parentElement && getComputedStyle(cur.parentElement).display === "block");
        if (stacked) {
          for (let next = cur.nextElementSibling; next; next = next.nextElementSibling) {
            if (next instanceof HTMLElement && getComputedStyle(next).position !== "fixed") below += next.offsetHeight;
          }
        }
      }
      setHeight(Math.max(min, Math.floor(window.innerHeight - top - below - gap)));
    }
    measure();
    const observer = new ResizeObserver(measure); // content above it (alerts, cards) changing size
    observer.observe(document.body);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [el, gap, min, minWidth]);
  return height;
}
