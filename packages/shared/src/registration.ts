// Vehicle registration numbers. Mirrors api/app/registration.py (the API decides; the web form
// uses this for the live preview and the "unusual format" warning). Both run the cases in
// packages/shared/fixtures/registration-cases.json.

const STATE_CODES = new Set(
  ("AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB " +
    "PY RJ SK TN TR TS UA UK UP WB").split(" "),
);

const ALLOWED = /^[A-Z0-9 .-]+$/;
const SEPARATORS = /[ .-]+/g;
const STANDARD = /^([A-Z]{2})([0-9]{1,2})([A-Z]{0,3})([0-9]{1,4})$/;
const BHARAT = /^([0-9]{2})BH([0-9]{4})([A-Z]{1,2})$/;
export const REGISTRATION_MAX_LENGTH = 20;

export type RegistrationCheck =
  | { ok: true; value: string; unusual: boolean }
  | { ok: false; error: string };

/** Normalize a typed registration number: `dl 1la 1120` -> `DL-1LA-1120`. */
export function checkRegistration(raw: string): RegistrationCheck {
  const s = (raw ?? "").trim().toUpperCase();
  if (!s) return { ok: false, error: "Enter a registration number" };
  if (s.length > REGISTRATION_MAX_LENGTH || !ALLOWED.test(s)) {
    return { ok: false, error: "Use only letters, digits, spaces and hyphens" };
  }
  const compact = s.replace(SEPARATORS, "");
  if (compact.length < 4 || !/[0-9]/.test(compact)) {
    return { ok: false, error: "This doesn't look like a registration number" };
  }
  let m = STANDARD.exec(compact);
  if (m) {
    const [, state, district, series, number] = m;
    return {
      ok: true,
      value: `${state}-${district}${series}-${number}`,
      unusual: !STATE_CODES.has(state),
    };
  }
  m = BHARAT.exec(compact);
  if (m) {
    const [, year, number, letters] = m;
    return { ok: true, value: `${year}-BH-${number}-${letters}`, unusual: false };
  }
  return { ok: true, value: s.replace(SEPARATORS, "-").replace(/^-+|-+$/g, ""), unusual: true };
}
