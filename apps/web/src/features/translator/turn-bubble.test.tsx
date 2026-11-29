import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { wsUrl } from "@/lib/ws/translation-socket";

import { type TurnView, TurnBubble } from "./turn-bubble";

const transcript = {
  id: "t1", sequence: 1, speaker_role: "doctor", speaker_attribution: "selected", input_mode: "voice", language: "en", language_confidence: null,
  text: "Take Paracetamol 650 mg twice daily", corrected_text: null, asr_confidence: null, duration_ms: 1800,
  provider: "sarvam", is_mock: false, created_at: "2026-11-27T10:00:00Z",
};
const translation = {
  id: "tr1", source_language: "en", target_language: "kn",
  translated_text: "ಪ್ಯಾರಸಿಟಮಾಲ್ 65 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ", corrected_text: null, back_translation: null,
  confidence: 0.4, confidence_band: "low",
  warnings: [{ code: "numeric_mismatch", severity: "high", message: "Numbers differ between the original and the translation.", detail: "missing 650; added 65" }],
  protected_terms: [{ kind: "drug", text: "Paracetamol" }, { kind: "dose", text: "650 mg" }],
  provider: "sarvam", is_mock: false,
};

function renderTurn(patch: Partial<TurnView> = {}) {
  const turn: TurnView = { key: "k", speaker: "doctor", status: "done", transcript, translation, audioUrl: "/a", ...patch };
  return render(<ul><TurnBubble turn={turn} onReplay={vi.fn()} onCorrected={vi.fn()} /></ul>);
}

describe("TurnBubble", () => {
  it("shows original, translation, low confidence and the numeric warning with detail", () => {
    renderTurn();
    expect(screen.getByTestId("original-text")).toHaveTextContent("Paracetamol 650 mg");
    expect(screen.getByTestId("translated-text")).toHaveTextContent("65 mg");
    expect(screen.getByTestId("confidence")).toHaveTextContent("Low confidence: please confirm");
    expect(screen.getByRole("list", { name: "Translation warnings" })).toHaveTextContent("missing 650; added 65");
  });

  it("lists medicines and doses so the doctor can verify them", () => {
    renderTurn();
    expect(screen.getByText("Medicines and doses mentioned:")).toBeInTheDocument();
    expect(screen.getByText("Paracetamol")).toBeInTheDocument();
    expect(screen.getByText("650 mg")).toBeInTheDocument();
  });

  it("shows the doctor's correction while keeping the machine translation available", () => {
    renderTurn({ translation: { ...translation, corrected_text: "ಪ್ಯಾರಸಿಟಮಾಲ್ 650 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ" } });
    expect(screen.getByTestId("translated-text")).toHaveTextContent("650 mg");
    expect(screen.getByText(/Corrected by doctor/)).toBeInTheDocument();
    expect(screen.getByText("ಪ್ಯಾರಸಿಟಮಾಲ್ 65 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ")).toBeInTheDocument();
  });

  it("shows the live caption while the person is still speaking, then the final transcript", () => {
    const { rerender } = renderTurn({
      speaker: "auto", status: "recording", transcript: undefined, translation: undefined,
      partial: "ನನಗೆ ಮೂರು", partialLanguage: "kn",
    });
    expect(screen.getByTestId("live-caption")).toHaveTextContent("ನನಗೆ ಮೂರು");
    expect(screen.getByTestId("live-caption")).toHaveAttribute("lang", "kn");
    expect(screen.getByText("Listening…")).toBeInTheDocument();
    const done: TurnView = { key: "k", speaker: "doctor", status: "done", transcript, translation, partial: "ನನಗೆ ಮೂರು" };
    rerender(<ul><TurnBubble turn={done} onReplay={vi.fn()} onCorrected={vi.fn()} /></ul>);
    expect(screen.queryByTestId("live-caption")).not.toBeInTheDocument();
    expect(screen.getByTestId("original-text")).toBeInTheDocument();
  });

  it("renders processing and error states", () => {
    const { unmount } = renderTurn({ status: "processing", transcript: undefined, translation: undefined });
    expect(screen.getByText("Translating…")).toBeInTheDocument();
    unmount();
    renderTurn({ status: "error", error: "No speech captured.", transcript: undefined, translation: undefined });
    expect(screen.getByRole("alert")).toHaveTextContent("No speech captured.");
  });
});

describe("compact turn", () => {
  it("keeps every safety item visible without opening the details", () => {
    renderTurn(); // low confidence, a numbers warning, medicines
    expect(screen.getByRole("list", { name: "Translation warnings" })).toBeVisible();
    expect(screen.getByText("Low confidence: please confirm")).toBeVisible();
    expect(screen.getByText("Medicines and doses mentioned:")).toBeVisible();
    expect(screen.getByRole("button", { name: "Correct" })).toBeInTheDocument(); // reachable by keyboard
  });

  it("shows high confidence as a dot, still named for screen readers", () => {
    renderTurn({ translation: { ...translation, confidence: 0.95, confidence_band: "high", warnings: [] } });
    expect(screen.getByTestId("confidence")).toHaveTextContent("High confidence");
    expect(screen.getByText("High confidence")).toHaveClass("sr-only");
  });

  it("opens details: the whole original line and the target language", () => {
    renderTurn();
    const original = screen.getByTestId("original-text").parentElement!;
    expect(original).toHaveClass("truncate");
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(original).not.toHaveClass("truncate");
    expect(screen.getByText(/Translated to Kannada/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide details" })).toHaveAttribute("aria-expanded", "true");
  });
});

describe("wsUrl", () => {
  it("uses the page origin with ws/wss", () => {
    expect(wsUrl("/api/v1/ws/translation/x?ticket=y")).toBe(`ws://${window.location.host}/api/v1/ws/translation/x?ticket=y`);
  });
});

describe("text-only languages", () => {
  it("shows a text-only note and right-to-left text instead of a replay button", () => {
    renderTurn({
      translation: { ...translation, id: "tr-ur", target_language: "ur", translated_text: "کھانسی ہے؟", warnings: [] },
      audioUrl: null,
    });
    expect(screen.getByTestId("text-only")).toHaveTextContent("no spoken playback in Urdu");
    expect(screen.getByTestId("translated-text")).toHaveAttribute("dir", "rtl");
    expect(screen.queryByRole("button", { name: /Replay/ })).toBeNull();
  });
});
