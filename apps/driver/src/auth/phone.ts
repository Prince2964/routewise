/**
 * The phone number the driver types. India only for now: a 10-digit mobile number (starting
 * 6-9), optionally with +91, 91 or a leading 0. The API normalizes again (app.phone); this is
 * just to catch typos before sending and to show the number back as "+91 98765 43210".
 */
export function digitsOf(input: string): string {
  return input.replace(/\D/g, "");
}

/** E.164 (+91XXXXXXXXXX), or null when it isn't an Indian mobile number. */
export function toE164(input: string): string | null {
  let d = digitsOf(input);
  if (d.length === 12 && d.startsWith("91")) d = d.slice(2);
  else if (d.length === 11 && d.startsWith("0")) d = d.slice(1);
  return /^[6-9]\d{9}$/.test(d) ? `+91${d}` : null;
}

/** "+919876543210" -> "+91 98765 43210" */
export function formatPhone(e164: string): string {
  const m = /^\+91(\d{5})(\d{5})$/.exec(e164);
  return m ? `+91 ${m[1]} ${m[2]}` : e164;
}
