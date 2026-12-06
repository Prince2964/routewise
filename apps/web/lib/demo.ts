// "Try the demo" (#119): the demo dispatcher's credentials, from the server's environment.
// The API's `seed-demo` keeps that account from the same two variables. They never reach the
// browser: the button posts to /api/auth/demo, which signs in on the server.
import "server-only";

export function demoAccount(): { email: string; password: string } | null {
  const email = process.env.DEMO_CONSOLE_EMAIL?.trim();
  const password = process.env.DEMO_CONSOLE_PASSWORD;
  return email && password ? { email, password } : null;
}

export function demoEnabled(): boolean {
  return demoAccount() !== null;
}
