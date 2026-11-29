/**
 * Compare two stored versions of a clinical note, section by section (Phase 3 follow-up).
 * Items keep their id across edits, so they are matched by id: same id with new text or provenance is a
 * change, an id only in the older version was removed, an id only in the newer one was added.
 */

export type DiffItem = { id?: string; text: string; provenance: string };
export type DiffSectionInput = { items?: DiffItem[] } | undefined;
export type DiffDraft = { sections?: Record<string, DiffSectionInput> };

/** Items saved by the API always have an id; fall back to the text so a malformed item still compares. */
const keyOf = (i: DiffItem): string => i.id ?? `text:${i.text}`;

export type ItemChange =
  | { kind: "added"; after: DiffItem }
  | { kind: "removed"; before: DiffItem }
  | { kind: "changed"; before: DiffItem; after: DiffItem };

export type SectionDiff = { section: string; changes: ItemChange[]; unchanged: number };

export function diffDrafts(before: DiffDraft, after: DiffDraft, order: readonly string[]): SectionDiff[] {
  const b = before.sections ?? {};
  const a = after.sections ?? {};
  const keys = [...order, ...Object.keys({ ...b, ...a }).filter((k) => !order.includes(k))];
  const result: SectionDiff[] = [];
  for (const section of keys) {
    const old = b[section]?.items ?? [];
    const neu = a[section]?.items ?? [];
    const oldById = new Map(old.map((i) => [keyOf(i), i]));
    const newIds = new Set(neu.map(keyOf));
    const changes: ItemChange[] = [];
    let unchanged = 0;
    for (const item of neu) {
      const prev = oldById.get(keyOf(item));
      if (!prev) changes.push({ kind: "added", after: item });
      else if (prev.text !== item.text || prev.provenance !== item.provenance)
        changes.push({ kind: "changed", before: prev, after: item });
      else unchanged += 1;
    }
    for (const item of old) if (!newIds.has(keyOf(item))) changes.push({ kind: "removed", before: item });
    if (changes.length) result.push({ section, changes, unchanged });
  }
  return result;
}
