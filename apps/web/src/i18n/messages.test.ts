import { describe, expect, it } from "vitest";

import { NAV_ITEMS } from "@/lib/navigation";

import en from "./messages/en.json";
import hi from "./messages/hi.json";
import kn from "./messages/kn.json";

type Tree = Record<string, unknown>;

function keys(tree: Tree, prefix = ""): string[] {
  return Object.entries(tree).flatMap(([k, v]) =>
    k === "_meta" ? [] : typeof v === "object" && v !== null ? keys(v as Tree, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}

function placeholders(text: string): string[] {
  return [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1] ?? "").sort();
}

describe("screen language messages", () => {
  it("Kannada and Hindi have every English key and the same {placeholders}", () => {
    const source = keys(en);
    for (const [name, messages] of [["kn", kn], ["hi", hi]] as const) {
      expect(keys(messages), name).toEqual(source);
      for (const key of source) {
        const get = (t: Tree) => key.split(".").reduce<unknown>((node, part) => (node as Tree)[part], t) as string;
        expect(placeholders(get(messages)), `${name}:${key}`).toEqual(placeholders(get(en)));
      }
    }
  });

  it("every navigation item has a label in each language", () => {
    for (const item of NAV_ITEMS) expect(Object.keys(en.nav)).toContain(item.key);
  });

  it("drafts are marked unreviewed until a native speaker signs them off", () => {
    expect(en._meta.reviewed).toBe(true);
    expect(kn._meta.reviewed).toBe(false);
    expect(hi._meta.reviewed).toBe(false);
  });
});
