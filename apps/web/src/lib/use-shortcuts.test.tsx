import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { shortcutKey, useShortcuts } from "./use-shortcuts";

function Harness({ map }: { map: Parameters<typeof useShortcuts>[0] }) {
  useShortcuts(map);
  return <input aria-label="field" />;
}

describe("shortcutKey", () => {
  it("names letters, shifted letters, symbols and special keys", () => {
    expect(shortcutKey({ key: "L", shiftKey: false })).toBe("l");
    expect(shortcutKey({ key: "E", shiftKey: true })).toBe("shift+e");
    expect(shortcutKey({ key: "?", shiftKey: true })).toBe("?");
    expect(shortcutKey({ key: "Enter", shiftKey: false })).toBe("Enter");
  });
});

describe("useShortcuts", () => {
  it("runs the action for its key, but never while typing or with Ctrl held", () => {
    const live = vi.fn();
    const leave = vi.fn();
    const { getByLabelText } = render(<Harness map={{ l: live, Escape: leave }} />);
    fireEvent.keyDown(window, { key: "l" });
    expect(live).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { key: "l", ctrlKey: true }); // browser shortcut: untouched
    fireEvent.keyDown(getByLabelText("field"), { key: "l" }); // typing a message
    expect(live).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(getByLabelText("field"), { key: "Escape" }); // Escape works in a field, to leave it
    expect(leave).toHaveBeenCalledTimes(1);
  });

  it("passes a key on when its action had nothing to do", () => {
    const inner = vi.fn(() => false);
    const outer = vi.fn();
    render(<><Harness map={{ Escape: inner }} /><Harness map={{ Escape: outer }} /></>);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).toHaveBeenCalledTimes(1);
  });

  it("ignores held-down repeats", () => {
    const toggle = vi.fn();
    render(<Harness map={{ d: toggle }} />);
    fireEvent.keyDown(window, { key: "d" });
    fireEvent.keyDown(window, { key: "d", repeat: true });
    expect(toggle).toHaveBeenCalledTimes(1);
  });
});
