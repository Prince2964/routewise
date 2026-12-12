import { act, fireEvent, render, screen, waitFor } from "@testing-library/react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { Text } from "react-native";
import type { AuthResponse } from "@routewise/shared";

import i18n, { deviceLanguage } from "../i18n";
import { AuthProvider, useAuth } from "../auth/AuthProvider";
import type { Session, TokenStore } from "../auth/tokens";
import { LoginScreen } from "./LoginScreen";

const PHONE = "+919000021001";

const AUTH: AuthResponse = {
  accessToken: "access-1",
  refreshToken: "refresh-1",
  tokenType: "bearer",
  expiresIn: 900,
  user: { id: "u1", orgId: "o1", name: "Ravi Kumar", role: "driver", email: null, phone: PHONE },
};

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });

type Handler = (path: string, body: Record<string, string>, method: string) => Response;

function memoryStore(): TokenStore & { current: Session | null } {
  const s = {
    current: null as Session | null,
    load: async () => s.current,
    save: async (next: Session) => void (s.current = next),
    clear: async () => void (s.current = null),
  };
  return s;
}

const defaultHandler: Handler = (path, body) => {
  if (path === "/v1/auth/otp/request") return json(202, { expiresInS: 300, retryAfterS: 30 });
  if (path === "/v1/auth/otp/verify") {
    return body.code === "123456"
      ? json(200, AUTH)
      : json(401, { error: { code: "invalid_code", message: "wrong or expired code", requestId: null } });
  }
  return json(404, { error: { code: "not_found", message: "no", requestId: null } });
};

function Probe() {
  const { state } = useAuth();
  return <Text testID="auth-status">{state.status}</Text>;
}

async function renderLogin(handler: Handler = defaultHandler) {
  const calls: { path: string; body: Record<string, string> }[] = [];
  const fetchImpl = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const path = String(url).replace("http://api.test", "");
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    const method = init?.method ?? "GET";
    // Asking whether "Try the driver app" is offered (#146) happens on every render of the screen.
    if (!(path === "/v1/auth/demo-driver" && method === "GET")) calls.push({ path, body });
    return handler(path, body, method);
  }) as unknown as typeof fetch;
  const tokens = memoryStore();
  await render(
    <SafeAreaProvider initialMetrics={{ frame: { x: 0, y: 0, width: 360, height: 760 }, insets: { top: 0, left: 0, right: 0, bottom: 0 } }}>
      <AuthProvider tokens={tokens} baseUrl="http://api.test" fetchImpl={fetchImpl}>
        <Probe />
        <LoginScreen />
      </AuthProvider>
    </SafeAreaProvider>,
  );
  await waitFor(() => expect(screen.getByTestId("auth-status")).toHaveTextContent("signedOut"));
  return { calls, tokens };
}

async function sendCodeTo(number: string) {
  await fireEvent.changeText(screen.getByTestId("phone-input"), number);
  await fireEvent.press(screen.getByTestId("send-code"));
  await screen.findByTestId("code-input");
}

beforeEach(async () => {
  jest.useFakeTimers();
  await act(() => i18n.changeLanguage("en"));
});

afterEach(() => {
  jest.useRealTimers();
});

test("a number that isn't a mobile number is caught before sending", async () => {
  const { calls } = await renderLogin();
  await fireEvent.changeText(screen.getByTestId("phone-input"), "12345");
  await fireEvent.press(screen.getByTestId("send-code"));
  expect(screen.getByTestId("login-error")).toHaveTextContent("Enter a 10-digit mobile number");
  expect(calls).toEqual([]);
});

test("send a code, then sign in with it", async () => {
  const { calls, tokens } = await renderLogin();
  await sendCodeTo("90000 21001");
  expect(calls[0]).toEqual({ path: "/v1/auth/otp/request", body: { phone: PHONE } });
  expect(screen.getByText("We sent a 6-digit code to +91 90000 21001")).toBeTruthy();

  // Six digits submit on their own.
  await fireEvent.changeText(screen.getByTestId("code-input"), "123456");
  await waitFor(() => expect(screen.getByTestId("auth-status")).toHaveTextContent("signedIn"));
  expect(calls[1]).toEqual({ path: "/v1/auth/otp/verify", body: { phone: PHONE, code: "123456" } });
  expect(tokens.current).toMatchObject({ accessToken: "access-1", refreshToken: "refresh-1" });
});

test("a wrong code shows a translated message and clears the box", async () => {
  await renderLogin();
  await sendCodeTo("9000021001");
  await fireEvent.changeText(screen.getByTestId("code-input"), "000000");
  expect(await screen.findByTestId("login-error")).toHaveTextContent(
    /^That code is wrong or has expired./,
  );
  expect(screen.queryByText("wrong or expired code")).toBeNull(); // never the server's English
  expect(screen.getByTestId("code-input").props.value).toBe("");
  expect(screen.getByTestId("auth-status")).toHaveTextContent("signedOut");
});

test("a short code isn't sent", async () => {
  const { calls } = await renderLogin();
  await sendCodeTo("9000021001");
  await fireEvent.changeText(screen.getByTestId("code-input"), "123");
  await fireEvent.press(screen.getByTestId("verify"));
  expect(screen.getByTestId("login-error")).toHaveTextContent("Enter the 6-digit code");
  expect(calls.map((c) => c.path)).toEqual(["/v1/auth/otp/request"]);
});

test("resend is locked for the API's cooldown, then sends a new code", async () => {
  const { calls } = await renderLogin();
  await sendCodeTo("9000021001");
  const resend = screen.getByTestId("resend");
  expect(resend).toHaveTextContent("Resend code in 30 s");
  expect(resend).toBeDisabled();

  await act(() => jest.advanceTimersByTimeAsync(10_000));
  expect(screen.getByTestId("resend")).toHaveTextContent("Resend code in 20 s");

  await act(() => jest.advanceTimersByTimeAsync(20_000));
  expect(screen.getByTestId("resend")).toHaveTextContent("Resend code");
  expect(screen.getByTestId("resend")).toBeEnabled();

  await fireEvent.press(screen.getByTestId("resend"));
  expect(await screen.findByTestId("login-notice")).toHaveTextContent("A new code is on its way");
  expect(calls.filter((c) => c.path === "/v1/auth/otp/request")).toHaveLength(2);
  expect(screen.getByTestId("resend")).toHaveTextContent("Resend code in 30 s");
});

test("too many requests shows the wait from Retry-After", async () => {
  await renderLogin((path) =>
    path === "/v1/auth/otp/request"
      ? json(429, { error: { code: "too_many_requests", message: "x", requestId: null } }, { "Retry-After": "45" })
      : json(404, {}),
  );
  await fireEvent.changeText(screen.getByTestId("phone-input"), "9000021001");
  await fireEvent.press(screen.getByTestId("send-code"));
  expect(await screen.findByTestId("login-error")).toHaveTextContent(
    "Too many tries. Wait 45 s and try again.",
  );
});

test("no connection shows a connection message", async () => {
  await renderLogin(() => {
    throw new TypeError("Network request failed");
  });
  await fireEvent.changeText(screen.getByTestId("phone-input"), "9000021001");
  await fireEvent.press(screen.getByTestId("send-code"));
  expect(await screen.findByTestId("login-error")).toHaveTextContent(/^Can't reach RouteWise./);
});

test("change number goes back to the phone step", async () => {
  await renderLogin();
  await sendCodeTo("9000021001");
  await fireEvent.press(screen.getByTestId("change-number"));
  expect(screen.getByTestId("phone-input")).toBeTruthy();
});

test("हिंदी / English switch translates the screen and is remembered", async () => {
  const SecureStore = jest.requireMock("expo-secure-store");
  await renderLogin();
  expect(screen.getByText("Send code")).toBeTruthy();
  expect(screen.getByTestId("language-en")).toBeSelected();

  await fireEvent.press(screen.getByTestId("language-hi"));
  expect(screen.getByText("कोड भेजें")).toBeTruthy();
  expect(screen.getByText("मोबाइल नंबर")).toBeTruthy();
  expect(screen.getByTestId("language-hi")).toBeSelected();
  expect(await SecureStore.getItemAsync("rw.language")).toBe("hi");

  // Errors are translated too.
  await fireEvent.press(screen.getByText("कोड भेजें"));
  expect(screen.getByTestId("login-error")).toHaveTextContent("10 अंकों का मोबाइल नंबर डालें");

  await fireEvent.press(screen.getByTestId("language-en"));
  expect(screen.getByText("Send code")).toBeTruthy();
});

test("a phone set to Hindi starts in Hindi; anything else starts in English", () => {
  const { getLocales } = jest.requireMock("expo-localization");
  getLocales.mockReturnValueOnce([{ languageCode: "hi", languageTag: "hi-IN" }]);
  expect(deviceLanguage()).toBe("hi");
  getLocales.mockReturnValueOnce([{ languageCode: "ta", languageTag: "ta-IN" }]);
  expect(deviceLanguage()).toBe("en");
  getLocales.mockReturnValueOnce([]);
  expect(deviceLanguage()).toBe("en");
});

// --------------------------------------------------------------------------- Try the driver app (#146)

const demoHandler =
  (start: () => Response): Handler =>
  (path, body, method) => {
    if (path === "/v1/auth/demo-driver")
      return method === "GET" ? json(200, { available: true }) : start();
    return defaultHandler(path, body, method);
  };

test("the demo card shows only when the API offers it", async () => {
  await renderLogin();
  expect(screen.queryByTestId("demo-card")).toBeNull();
});

test("Try the driver app signs in as a visitor", async () => {
  const { calls, tokens } = await renderLogin(demoHandler(() => json(200, AUTH)));
  await screen.findByTestId("demo-card");
  await fireEvent.press(screen.getByTestId("try-demo"));
  await waitFor(() => expect(screen.getByTestId("auth-status")).toHaveTextContent("signedIn"));
  expect(calls).toEqual([{ path: "/v1/auth/demo-driver", body: {} }]);
  expect(tokens.current?.accessToken).toBe("access-1");
});

test("a busy demo says to try again later", async () => {
  await renderLogin(
    demoHandler(() =>
      json(
        429,
        { error: { code: "demo_busy", message: "busy", requestId: null } },
        { "Retry-After": "300" },
      ),
    ),
  );
  await fireEvent.press(await screen.findByTestId("try-demo"));
  expect(await screen.findByTestId("login-error")).toHaveTextContent(
    "Lots of people are trying the app right now. Try again in a few minutes.",
  );
  expect(screen.getByTestId("auth-status")).toHaveTextContent("signedOut");
});
