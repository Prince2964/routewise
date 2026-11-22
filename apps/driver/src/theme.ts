/** The driver app's colours, from the shared tokens (packages/shared/src/design.ts). */
import { BRAND, STATUS, TEXT } from "@routewise/shared";

export const colors = {
  brand: BRAND.primary,
  brandSubtle: BRAND.primarySubtle,
  onBrand: "#FFFFFF",
  text: TEXT.primary,
  textMuted: TEXT.secondary,
  error: STATUS.failed.fg,
  errorBg: STATUS.failed.bg,
  page: "#F7F5F2", // content-layout page background (design/README.md)
  card: "#FFFFFF",
  border: "#D6D3D1",
  disabled: "#A8A29E",
  success: STATUS.on_time.fg,
  successBg: STATUS.on_time.bg,
  warning: STATUS.delayed.fg,
  warningBg: STATUS.delayed.bg,
  neutral: STATUS.completed.fg,
  neutralBg: STATUS.completed.bg,
} as const;

/** Big touch targets: drivers use the app with one hand, often in gloves or sun glare. */
export const TOUCH = 52;
