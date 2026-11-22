import en from "./en.json";
import hi from "./hi.json";

type Tree = { [key: string]: string | Tree };

function leaves(tree: Tree, prefix = ""): Map<string, string> {
  const out = new Map<string, string>();
  for (const [k, v] of Object.entries(tree)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === "string") out.set(key, v);
    else for (const [kk, vv] of leaves(v, key)) out.set(kk, vv);
  }
  return out;
}

const placeholders = (s: string) => [...s.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((m) => m[1]).sort();

const EN = leaves(en as Tree);
const HI = leaves(hi as Tree);

describe("translations", () => {
  test("every English key has a Hindi translation", () => {
    const missing = [...EN.keys()].filter((k) => !HI.get(k)?.trim());
    expect(missing).toEqual([]);
  });

  test("Hindi has no keys that English lacks", () => {
    expect([...HI.keys()].filter((k) => !EN.has(k))).toEqual([]);
  });

  test("both languages use the same {{placeholders}}", () => {
    const wrong = [...EN].filter(([k, v]) => HI.has(k) && placeholders(v).join() !== placeholders(HI.get(k)!).join());
    expect(wrong.map(([k]) => k)).toEqual([]);
  });

  test("every server error code the app handles has a message", () => {
    for (const code of ["invalid_code", "too_many_requests", "network", "unknown"]) {
      expect(EN.get(`errors.${code}`)).toBeTruthy();
    }
  });
});
