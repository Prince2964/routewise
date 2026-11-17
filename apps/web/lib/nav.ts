import {
  BarChart3,
  ClipboardList,
  Radar,
  Route,
  Settings,
  Truck,
  UsersRound,
  type LucideIcon,
} from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon; layout: "map" | "content" };

/** The one dock order (design/README.md). Settings is pinned to the bottom of the dock. */
export const NAV: NavItem[] = [
  { href: "/live-ops", label: "Live Ops", icon: Radar, layout: "map" },
  { href: "/orders", label: "Orders", icon: ClipboardList, layout: "content" },
  { href: "/route-planner", label: "Route Planner", icon: Route, layout: "map" },
  { href: "/vehicles", label: "Vehicles", icon: Truck, layout: "content" },
  { href: "/drivers", label: "Drivers", icon: UsersRound, layout: "content" },
  { href: "/analytics", label: "Analytics", icon: BarChart3, layout: "content" },
];

export const SETTINGS: NavItem = {
  href: "/settings",
  label: "Settings",
  icon: Settings,
  layout: "content",
};

export function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}
