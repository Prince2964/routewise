import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { me } from "@/test/fixtures";

import { DEMO_NOTE, DemoBanner } from "./demo-badge";
import { IconDock } from "./icon-dock";
import { TopCluster } from "./top-cluster";
import { initials, UserMenu } from "./user-menu";

const nav = { pathname: "/live-ops", search: "" };
const router = { replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => router,
}));
const toastError = vi.fn();
vi.mock("sonner", () => ({ toast: { error: (msg: string) => toastError(msg) } }));

beforeEach(() => {
  router.replace.mockReset();
  router.refresh.mockReset();
  toastError.mockReset();
  document.cookie = "rw_csrf=tok-1";
});

function renderDock(pathname: string, search = "") {
  nav.pathname = pathname;
  nav.search = search;
  return render(
    <TooltipProvider>
      <IconDock />
    </TooltipProvider>,
  );
}

describe("IconDock", () => {
  it("lists the sections in the one approved order, Settings last", () => {
    renderDock("/live-ops");
    const dock = screen.getByRole("navigation", { name: "Main" });
    const labels = within(dock)
      .getAllByRole("link")
      .map((a) => a.getAttribute("aria-label"));
    expect(labels).toEqual([
      "RouteWise home",
      "Live Ops",
      "Orders",
      "Route Planner",
      "Vehicles",
      "Drivers",
      "Analytics",
      "Settings",
    ]);
  });

  it.each([
    ["/live-ops", "Live Ops"],
    ["/orders", "Orders"],
    ["/orders/123", "Orders"],
    ["/settings", "Settings"],
  ])("marks %s as %s", (pathname, label) => {
    renderDock(pathname);
    const current = screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page");
    expect(current.map((a) => a.getAttribute("aria-label"))).toEqual([label]);
  });

  it("keeps the selected depot when moving between sections", () => {
    renderDock("/vehicles", "depot=d-1&id=x");
    expect(screen.getByRole("link", { name: "Drivers" })).toHaveAttribute("href", "/drivers?depot=d-1");
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings?depot=d-1");
  });

  it("does not mark /ordersx as Orders", () => {
    renderDock("/ordersx");
    expect(screen.getByRole("link", { name: "Orders" })).not.toHaveAttribute("aria-current");
  });
});

describe("UserMenu", () => {
  it("computes initials", () => {
    expect(initials("Priya Sharma")).toBe("PS");
    expect(initials("  rahul  ")).toBe("R");
    expect(initials("Anil Kumar Verma")).toBe("AV");
  });

  it("shows the user and logs out", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<UserMenu me={me()} />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: /Priya Sharma/ }));
    const menu = await screen.findByRole("menu");
    expect(menu).toHaveTextContent("priya@sharmalogistics.test");
    expect(menu).toHaveTextContent("Org Admin");

    await user.click(within(menu).getByRole("menuitem", { name: "Log out" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/auth/logout", expect.objectContaining({ method: "POST" }));
    expect(fetchMock.mock.calls[0][1].headers["x-csrf-token"]).toBe("tok-1");
    expect(router.replace).toHaveBeenCalledWith("/login");
  });

  it("stays signed in and says so when logout fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    render(<UserMenu me={me("dispatcher")} />);
    const user = userEvent.setup();
    await user.click(screen.getByTestId("user-menu"));
    await user.click(await screen.findByRole("menuitem", { name: "Log out" }));
    expect(toastError).toHaveBeenCalled();
    expect(router.replace).not.toHaveBeenCalled();
  });
});

describe("demo banner (#120)", () => {
  it("is a strip with the whole note, outside the top-right cluster", async () => {
    const m = me("dispatcher");
    const { unmount } = render(
      <TooltipProvider>
        <TopCluster me={{ ...m, org: { ...m.org, isDemo: true } }} depots={[]} />
      </TooltipProvider>,
    );
    // The cluster stays as wide as in any org: page headers leave it room.
    expect(screen.queryByRole("note")).toBeNull();
    unmount();

    render(<DemoBanner />);
    const banner = screen.getByRole("note");
    expect(banner).toHaveAttribute("title", DEMO_NOTE);
    expect(banner.textContent).toContain(DEMO_NOTE);
    expect(banner.className).toContain("sticky");
    expect(DEMO_NOTE).toMatch(/reset every night at 05:00 IST/);
    expect(DEMO_NOTE).toMatch(/Don't enter real customer data/);

    const axe = (await import("axe-core")).default;
    const res = await axe.run(document.body, {
      rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
    });
    expect(res.violations.map((v) => v.id)).toEqual([]);
  });
});
