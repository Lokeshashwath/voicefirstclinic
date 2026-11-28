/**
 * Languages supported end to end (speech in, translation, language ID, speech out). Mirrors
 * apps/api/app/core/languages.py; codes are ISO 639-1 (Odia is "or").
 */
export const LANGUAGES = [
  { code: "en", name: "English", native: "English" },
  { code: "hi", name: "Hindi", native: "हिन्दी" },
  { code: "bn", name: "Bengali", native: "বাংলা" },
  { code: "gu", name: "Gujarati", native: "ગુજરાતી" },
  { code: "kn", name: "Kannada", native: "ಕನ್ನಡ" },
  { code: "ml", name: "Malayalam", native: "മലയാളം" },
  { code: "mr", name: "Marathi", native: "मराठी" },
  { code: "or", name: "Odia", native: "ଓଡ଼ିଆ" },
  { code: "pa", name: "Punjabi", native: "ਪੰਜਾਬੀ" },
  { code: "ta", name: "Tamil", native: "தமிழ்" },
  { code: "te", name: "Telugu", native: "తెలుగు" },
] as const;

export type LanguageCode = (typeof LANGUAGES)[number]["code"];

export const LANGUAGE_CODES = LANGUAGES.map((l) => l.code) as [LanguageCode, ...LanguageCode[]];

export const LANGUAGE_LABEL: Record<string, string> = Object.fromEntries(LANGUAGES.map((l) => [l.code, l.name]));

/** "Kannada (ಕನ್ನಡ)", or just "English". */
export function languageOptionLabel(l: (typeof LANGUAGES)[number]): string {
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
