import { type Lang, languageOptionLabel, TEXT_ONLY_LANGUAGES, VOICE_LANGUAGES } from "@/lib/languages";

/** <option>s for a language <select>, grouped by tier. Text-only languages have no spoken playback. */
export function LanguageOptions({ native = true }: { native?: boolean }) {
  const label = (l: Lang) => (native ? languageOptionLabel(l) : l.name);
  return (
    <>
      <optgroup label="Voice and text">
        {VOICE_LANGUAGES.map((l) => <option key={l.code} value={l.code}>{label(l)}</option>)}
      </optgroup>
      <optgroup label="Text only (no spoken playback)">
        {TEXT_ONLY_LANGUAGES.map((l) => <option key={l.code} value={l.code}>{label(l)}</option>)}
      </optgroup>
    </>
  );
}
