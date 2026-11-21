// What a server action returns to the browser. Plain data (no classes), so it serializes.
import type { ApiError, ApiErrorDetail } from "@routewise/shared";

export type FieldErrors = Record<string, string>;

export type ActionResult<T> =
  | { ok: true; data: T }
  | {
      ok: false;
      /** API error code, or "session_expired" (sign-in needed; the client refreshes). */
      code: string;
      message: string;
      /** Messages per form field (camelCase), from the API's error details. */
      fieldErrors: FieldErrors;
      /** Every detail the API sent (e.g. why a plan can't be published), when there were any. */
      details?: ApiErrorDetail[];
    };

/** The API's `details` (loc ["body", "phone"]) as { phone: "message" }. */
export function fieldErrorsOf(body: ApiError | null | undefined): FieldErrors {
  const out: FieldErrors = {};
  for (const d of body?.error.details ?? []) {
    const field = d.loc[d.loc.length - 1];
    if (d.loc[0] === "body" && field && !(field in out)) out[field] = sentence(d.message);
  }
  return out;
}

function sentence(message: string): string {
  return message ? message[0].toUpperCase() + message.slice(1) : message;
}
