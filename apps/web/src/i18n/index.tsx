"use client";

/**
 * Screen language (Phase 1 follow-up): English, Kannada, Hindi. Built on next-intl's `createTranslator`
 * (ICU messages). The choice lives in localStorage and is read with useSyncExternalStore (English on the
 * server and before hydration), so no provider is needed: unit tests and error pages render English.
 *
 * The choice is per device (localStorage). It changes screen text only; clinical documents, consent notices
 * and translations keep their own language. Kannada and Hindi messages are machine drafts until reviewed
 * (`_meta.reviewed` in each file): the settings page says so.
 */
import { createTranslator } from "next-intl";
import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";

import en from "./messages/en.json";
import hi from "./messages/hi.json";
import kn from "./messages/kn.json";

export const UI_LANGUAGES = [
  { code: "en", label: "English" },
  { code: "kn", label: "ಕನ್ನಡ (Kannada)" },
  { code: "hi", label: "हिन्दी (Hindi)" },
] as const;
export type UiLanguage = (typeof UI_LANGUAGES)[number]["code"];
type Messages = typeof en;
type Namespace = Exclude<keyof Messages, "_meta">;

const MESSAGES: Record<UiLanguage, Messages> = { en, kn, hi };
const STORAGE_KEY = "cc.ui-language";

export function isReviewed(lang: UiLanguage): boolean {
  return MESSAGES[lang]._meta.reviewed;
}

const CHANGE_EVENT = "cc:ui-language";

function readStored(): UiLanguage {
  const value = window.localStorage.getItem(STORAGE_KEY);
  return value === "kn" || value === "hi" ? value : "en";
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("storage", onChange); // other tabs
  window.addEventListener(CHANGE_EVENT, onChange); // this tab
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(CHANGE_EVENT, onChange);
  };
}

/** The stored choice; English on the server and before hydration, so server and client HTML agree. */
export function useUiLanguage(): { language: UiLanguage; setLanguage: (l: UiLanguage) => void } {
  const language = useSyncExternalStore(subscribe, readStored, () => "en" as const);
  const setLanguage = useCallback((l: UiLanguage) => {
    window.localStorage.setItem(STORAGE_KEY, l);
    window.dispatchEvent(new Event(CHANGE_EVENT));
  }, []);
  return { language, setLanguage };
}

/** Keeps <html lang> in step with the screen language (screen readers pick the right voice). */
export function UiLanguageSync() {
  const { language } = useUiLanguage();
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);
  return null;
}

type Translate = (key: string, values?: Record<string, string | number>) => string;

/** `t("key", { values })` for one namespace. A key missing in kn/hi falls back to English. */
export function useT<N extends Namespace>(namespace: N) {
  const { language } = useUiLanguage();
  return useMemo(() => {
    // next-intl types each key's ICU arguments precisely; our wrapper takes keys of one namespace and a plain
    // values record, so the translator is widened through unknown (keys are still checked by the signature).
    const primary = createTranslator({ locale: language, messages: MESSAGES[language], namespace }) as unknown as Translate;
    const fallback = createTranslator({ locale: "en", messages: en, namespace }) as unknown as Translate;
    const own = MESSAGES[language][namespace] as Record<string, unknown>;
    return (key: keyof Messages[N] & string, values?: Record<string, string | number>): string =>
      (typeof own[key] === "string" ? primary : fallback)(key, values);
  }, [language, namespace]);
}
