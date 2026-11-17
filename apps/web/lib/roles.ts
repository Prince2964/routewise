import type { Role } from "@routewise/shared";

/** Roles that can use the web console. Drivers use the driver app. */
export const CONSOLE_ROLES: readonly Role[] = ["org_admin", "dispatcher"];

export const ROLE_LABEL: Record<Role, string> = {
  org_admin: "Org Admin",
  dispatcher: "Dispatcher",
  driver: "Driver",
};

export const DRIVER_MESSAGE =
  "This is a driver account. Drivers sign in with the RouteWise driver app.";
