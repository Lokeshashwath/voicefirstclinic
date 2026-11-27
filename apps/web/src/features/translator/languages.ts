export const LANGUAGES = [
  { code: "en", name: "English", native: "English" },
  { code: "kn", name: "Kannada", native: "ಕನ್ನಡ" },
  { code: "hi", name: "Hindi", native: "हिन्दी" },
] as const;

export type LanguageCode = (typeof LANGUAGES)[number]["code"];

export function languageName(code: string | null | undefined): string {
  if (!code) return "Auto-detect";
  const lang = LANGUAGES.find((l) => l.code === code);
  return lang ? `${lang.name} (${lang.native})` : code;
}

export function shortLanguage(code: string | null | undefined): string {
  return LANGUAGES.find((l) => l.code === code)?.name ?? (code ?? "?");
}
