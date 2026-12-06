import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DRIVER_MESSAGE } from "@/lib/roles";
import { json } from "@/test/fixtures";

import { LoginForm } from "./login-form";

const router = { replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

beforeEach(() => {
  router.replace.mockReset();
  router.refresh.mockReset();
  document.cookie = "rw_csrf=tok-1";
});

async function fillAndSubmit(email = "priya@sharmalogistics.test", password = "secret") {
  const user = userEvent.setup();
  if (email) await user.type(screen.getByLabelText("Work email"), email);
  if (password) await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return user;
}

describe("LoginForm", () => {
  it("posts credentials with the CSRF header and goes to `next`", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(200, { user: {} }));
    vi.stubGlobal("fetch", fetchMock);
    render(<LoginForm next="/orders" />);
    await fillAndSubmit();

    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/auth/login");
    expect(init.headers["x-csrf-token"]).toBe("tok-1");
    expect(JSON.parse(init.body)).toEqual({ email: "priya@sharmalogistics.test", password: "secret" });
    expect(router.replace).toHaveBeenCalledWith("/orders");
  });

  it("validates before calling the server", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<LoginForm next="/live-ops" />);
    await fillAndSubmit("not-an-email", "");

    expect(await screen.findByText("Enter a valid email address")).toBeInTheDocument();
    expect(screen.getByText("Enter your password")).toBeInTheDocument();
    expect(screen.getByLabelText("Work email")).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    [401, "invalid_credentials", {}, "Wrong email or password."],
    [403, "driver_account", {}, DRIVER_MESSAGE],
    [429, "too_many_requests", { "retry-after": "300" }, "Too many attempts. Try again in 5 min."],
    [503, "service_unavailable", {}, "Couldn't sign in right now. Try again."],
  ])("shows %s %s as an alert", async (status, code, headers, message) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(json(status, { error: { code, message: "x", requestId: null } }, headers)),
    );
    render(<LoginForm next="/live-ops" />);
    await fillAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("shows a generic error when the network fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    render(<LoginForm next="/live-ops" />);
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't sign in right now");
  });

  it("shows an error passed in from the URL", () => {
    render(<LoginForm next="/live-ops" initialError={DRIVER_MESSAGE} />);
    expect(screen.getByRole("alert")).toHaveTextContent(DRIVER_MESSAGE);
  });

  it("toggles password visibility", async () => {
    render(<LoginForm next="/live-ops" />);
    const user = userEvent.setup();
    const input = screen.getByLabelText("Password");
    expect(input).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(input).toHaveAttribute("type", "text");
    await user.click(screen.getByRole("button", { name: "Hide password" }));
    expect(input).toHaveAttribute("type", "password");
  });

  it("Try the demo (#119): hidden unless the server has a demo; signs in through /api/auth/demo", async () => {
    const { unmount } = render(<LoginForm next="/" />);
    expect(screen.queryByRole("button", { name: "Try the demo" })).toBeNull();
    unmount();

    const fetchMock = vi.fn().mockResolvedValue(json(200, { user: {} }));
    vi.stubGlobal("fetch", fetchMock);
    render(<LoginForm next="/route-planner" demo />);
    const button = screen.getByRole("button", { name: "Try the demo" });
    expect(button).toHaveAccessibleDescription(/Reset every night/);
    await userEvent.setup().click(button);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/auth/demo");
    expect(init.headers["x-csrf-token"]).toBe("tok-1");
    expect(JSON.parse(init.body)).toEqual({});
    expect(router.replace).toHaveBeenCalledWith("/route-planner");
  });

  it("Try the demo shows a refusal and can be tried again", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        json(429, { error: { code: "too_many_requests" } }, { "retry-after": "120" }),
      ),
    );
    render(<LoginForm next="/" demo />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Try the demo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many attempts. Try again in 2 min.");
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeEnabled();
    expect(router.replace).not.toHaveBeenCalled();
  });
});
