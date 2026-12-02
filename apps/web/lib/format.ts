// Display helpers. Clock times are seconds since midnight (as in the API and the solver).

/** "+919000000002" -> "+91 90000 00002"; other numbers are returned as stored. */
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

/** 125000 paise -> "₹1,250"; 125050 -> "₹1,250.50" (Indian digit grouping). */
export function formatRupees(paise: number): string {
  const rupees = paise / 100;
  return `₹${rupees.toLocaleString("en-IN", {
    minimumFractionDigits: paise % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  })}`;
}

/** "+919000000003" -> "+91 90••• 00003": enough to recognise, not to copy (lists only). */
export function maskPhone(phone: string | null | undefined): string {
  if (!phone) return "";
  const m = /^\+91(\d{2})\d{3}(\d{5})$/.exec(phone);
  return m ? `+91 ${m[1]}••• ${m[2]}` : `${phone.slice(0, 3)}••••${phone.slice(-4)}`;
}

/** Delivery window on one line: "09:00–12:00", or "Any time". */
export function timeWindow(start: number | null, end: number | null): string {
  return start === null || end === null ? "Any time" : `${clock(start)}–${clock(end)}`;
}

/** Today's date in India (YYYY-MM-DD), whatever the server's timezone. */
export function todayIST(now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(now);
}

/** "2026-11-19" -> "Thu, 19 Nov". */
export function formatDay(isoDate: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "UTC",
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(new Date(`${isoDate}T00:00:00Z`));
}
