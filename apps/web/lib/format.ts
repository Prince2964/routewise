// Display helpers. Clock times are seconds since midnight (as in the API and the solver).

/** "+919811045521" -> "+91 98110 45521"; other numbers are returned as stored. */
export function formatPhone(phone: string | null | undefined): string {
  if (!phone) return "";
  const m = /^\+91([6-9]\d{4})(\d{5})$/.exec(phone);
  return m ? `+91 ${m[1]} ${m[2]}` : phone;
}

/** 28800 -> "08:00"; 86400 -> "24:00". */
export function clock(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

/** "8:00", "08:00", "0800" -> 28800; "24:00" -> 86400; anything else -> null. */
export function parseClock(text: string): number | null {
  const m = /^(\d{1,2}):?(\d{2})$/.exec(text.trim());
  if (!m) return null;
  const h = Number(m[1]);
  const min = Number(m[2]);
  if (min > 59 || h > 24 || (h === 24 && min > 0)) return null;
  return h * 3600 + min * 60;
}

/** "28 Mar 2026" in India time. */
export function formatDate(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(new Date(iso));
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}
