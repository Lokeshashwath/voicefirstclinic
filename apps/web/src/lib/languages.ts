/**
 * Supported languages, in two tiers. Mirrors apps/api/app/core/languages.py.
 * Voice: speech in, translation and spoken playback. Text only: speech or text in and a translation
 * shown as text; no spoken playback and no automatic text language detection.
 * Codes are ISO 639-1 where one exists (Odia is "or"), else ISO 639-3.
 */
export const LANGUAGES = [
  { code: "en", name: "English", native: "English", voice: true, rtl: false },
  { code: "hi", name: "Hindi", native: "हिन्दी", voice: true, rtl: false },
  { code: "bn", name: "Bengali", native: "বাংলা", voice: true, rtl: false },
  { code: "gu", name: "Gujarati", native: "ગુજરાતી", voice: true, rtl: false },
  { code: "kn", name: "Kannada", native: "ಕನ್ನಡ", voice: true, rtl: false },
  { code: "ml", name: "Malayalam", native: "മലയാളം", voice: true, rtl: false },
  { code: "mr", name: "Marathi", native: "मराठी", voice: true, rtl: false },
  { code: "or", name: "Odia", native: "ଓଡ଼ିଆ", voice: true, rtl: false },
  { code: "pa", name: "Punjabi", native: "ਪੰਜਾਬੀ", voice: true, rtl: false },
  { code: "ta", name: "Tamil", native: "தமிழ்", voice: true, rtl: false },
  { code: "te", name: "Telugu", native: "తెలుగు", voice: true, rtl: false },
  { code: "as", name: "Assamese", native: "অসমীয়া", voice: false, rtl: false },
  { code: "brx", name: "Bodo", native: "बड़ो", voice: false, rtl: false },
  { code: "doi", name: "Dogri", native: "डोगरी", voice: false, rtl: false },
  { code: "kok", name: "Konkani", native: "कोंकणी", voice: false, rtl: false },
  { code: "ks", name: "Kashmiri", native: "کٲشُر", voice: false, rtl: true },
  { code: "mai", name: "Maithili", native: "मैथिली", voice: false, rtl: false },
  { code: "mni", name: "Manipuri", native: "ꯃꯤꯇꯩꯂꯣꯟ", voice: false, rtl: false },
  { code: "ne", name: "Nepali", native: "नेपाली", voice: false, rtl: false },
  { code: "sa", name: "Sanskrit", native: "संस्कृतम्", voice: false, rtl: false },
  { code: "sat", name: "Santali", native: "ᱥᱟᱱᱛᱟᱲᱤ", voice: false, rtl: false },
  { code: "sd", name: "Sindhi", native: "सिन्धी", voice: false, rtl: false },
  { code: "ur", name: "Urdu", native: "اردو", voice: false, rtl: true },
] as const;

export type Lang = (typeof LANGUAGES)[number];
export type LanguageCode = Lang["code"];

export const LANGUAGE_CODES = LANGUAGES.map((l) => l.code) as [LanguageCode, ...LanguageCode[]];
export const VOICE_LANGUAGES: readonly Lang[] = LANGUAGES.filter((l) => l.voice);
export const TEXT_ONLY_LANGUAGES: readonly Lang[] = LANGUAGES.filter((l) => !l.voice);

export const LANGUAGE_LABEL: Record<string, string> = Object.fromEntries(LANGUAGES.map((l) => [l.code, l.name]));

/** "Kannada (ಕನ್ನಡ)", or just "English". */
export function languageOptionLabel(l: Lang): string {
  return l.code === "en" ? l.name : `${l.name} (${l.native})`;
}

export function languageName(code: string | null | undefined): string {
  if (!code) return "Auto-detect";
  const lang = LANGUAGES.find((l) => l.code === code);
  return lang ? languageOptionLabel(lang) : code;
}

export function shortLanguage(code: string | null | undefined): string {
  return LANGUAGES.find((l) => l.code === code)?.name ?? (code ?? "?");
}

export function isLanguageCode(code: string | null | undefined): code is LanguageCode {
  return LANGUAGES.some((l) => l.code === code);
}

/** False for text-only languages (no spoken playback). Unknown codes count as voice. */
export function hasVoice(code: string | null | undefined): boolean {
  return LANGUAGES.find((l) => l.code === code)?.voice ?? true;
}

/** Text direction for a language, for the `dir` attribute. */
export function textDir(code: string | null | undefined): "rtl" | "ltr" | "auto" {
  const lang = LANGUAGES.find((l) => l.code === code);
  return lang ? (lang.rtl ? "rtl" : "ltr") : "auto";
}
