import { describe, expect, it } from "vitest";

import { diffDrafts } from "./version-diff";

const item = (id: string, text: string, provenance = "patient_reported") => ({ id, text, provenance });

describe("diffDrafts", () => {
  it("matches items by id and reports added, removed and changed per section", () => {
    const before = {
      sections: {
        chief_complaints: { items: [item("a", "Fever for 3 days"), item("b", "Sore throat")] },
        diagnosis: { items: [item("c", "Viral pharyngitis", "doctor_observed")] },
      },
    };
    const after = {
      sections: {
        chief_complaints: { items: [item("a", "Fever for 4 days"), item("d", "Cough")] },
        diagnosis: { items: [item("c", "Viral pharyngitis", "doctor_confirmed")] },
      },
    };
    const diff = diffDrafts(before, after, ["chief_complaints", "diagnosis"]);
    expect(diff.map((d) => d.section)).toEqual(["chief_complaints", "diagnosis"]);
    expect(diff[0]?.changes.map((c) => c.kind)).toEqual(["changed", "added", "removed"]);
    expect(diff[1]?.changes).toEqual([
      { kind: "changed", before: item("c", "Viral pharyngitis", "doctor_observed"), after: item("c", "Viral pharyngitis", "doctor_confirmed") },
    ]);
  });

  it("leaves out sections without changes and handles missing sections", () => {
    const same = { sections: { vitals: { items: [item("v", "BP 120/80")] } } };
    expect(diffDrafts(same, same, ["vitals"])).toEqual([]);
    const diff = diffDrafts({ sections: {} }, same, ["vitals"]);
    expect(diff).toEqual([{ section: "vitals", changes: [{ kind: "added", after: item("v", "BP 120/80") }], unchanged: 0 }]);
  });
});
