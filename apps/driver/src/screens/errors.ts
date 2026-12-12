import type { TFunction } from "i18next";

import { ApiRequestError } from "../api/client";

/** A translated message for anything a call can throw. Never the server's English text. */
export function errorText(t: TFunction, err: unknown): string {
  if (!(err instanceof ApiRequestError)) return t("errors.unknown");
  switch (err.code) {
    case "invalid_code":
      return t("errors.invalid_code");
    case "network":
      return t("errors.network");
    case "session_expired":
      return t("errors.session_expired");
    case "too_many_requests":
      return err.retryAfterS
        ? t("errors.too_many_requests", { seconds: err.retryAfterS })
        : t("errors.too_many_requests_later");
    case "demo_busy":
      return t("errors.demo_busy");
    case "validation_error":
      return t("errors.phoneInvalid");
    default:
      return t("errors.unknown");
  }
}
