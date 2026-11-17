import { DRIVER_MESSAGE } from "@/lib/roles";

/** Turns an API error code into what the user should read on the login page. */
export function loginErrorMessage(code: string | undefined, retryAfter: string | null): string {
  switch (code) {
    case "invalid_credentials":
      return "Wrong email or password.";
    case "account_disabled":
      return "This account is disabled. Contact your organisation's admin.";
    case "driver_account":
      return DRIVER_MESSAGE;
    case "too_many_requests": {
      const secs = Number(retryAfter ?? "60");
      const mins = Math.max(1, Math.ceil((Number.isFinite(secs) ? secs : 60) / 60));
      return `Too many attempts. Try again in ${mins} min.`;
    }
    case "csrf_failed":
      return "Your session expired. Refresh the page and try again.";
    default:
      return "Couldn't sign in right now. Try again.";
  }
}
