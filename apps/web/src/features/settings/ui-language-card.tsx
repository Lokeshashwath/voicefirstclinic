"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/native-select";
import { isReviewed, UI_LANGUAGES, type UiLanguage, useT, useUiLanguage } from "@/i18n";

/** Screen language for this device: English, Kannada or Hindi. */
export function UiLanguageCard() {
  const t = useT("settings");
  const { language, setLanguage } = useUiLanguage();
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("uiLanguage")}</CardTitle>
        <CardDescription>{t("uiLanguageHint")}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2">
        <label htmlFor="ui-language" className="sr-only">{t("uiLanguage")}</label>
        <NativeSelect id="ui-language" className="max-w-xs" value={language}
          onChange={(e) => setLanguage(e.target.value as UiLanguage)}>
          {UI_LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
        </NativeSelect>
        {!isReviewed("kn") || !isReviewed("hi") ? (
          <p className="text-xs text-muted-foreground">{t("draftNotice")}</p>
        ) : null}
      </CardContent>
    </Card>
  );
}
