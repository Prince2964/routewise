import type { Metadata } from "next";

import { Logo } from "@/components/brand/logo";
import { MapArt } from "@/components/shell/map-art";
import { safeNext } from "@/lib/auth/security";
import { demoEnabled } from "@/lib/demo";
import { loginErrorMessage } from "@/lib/login-errors";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string }>;
}) {
  const { next, error } = await searchParams;
  return (
    <div className="grid min-h-dvh lg:grid-cols-[55fr_45fr]">
      <aside className="relative hidden overflow-hidden lg:block">
        <MapArt className="absolute inset-0 size-full" />
        <div className="absolute bottom-10 left-10 flex flex-col items-start gap-4">
          <Logo size={44} className="text-[22px]" />
          <p className="rounded-lg bg-panel px-3 py-1.5 text-sm font-medium shadow-panel">
            Route planning and live operations for Indian fleets.
          </p>
        </div>
      </aside>

      <main className="flex flex-col items-center justify-center px-4 py-10">
        <div className="mb-8 lg:hidden">
          <Logo size={36} />
        </div>
        <div className="w-full max-w-[400px] rounded-xl bg-card p-8 shadow-card">
          <h1 className="text-[26px] leading-8 font-extrabold tracking-[-0.02em]">Sign in</h1>
          <p className="mt-2 mb-6 text-sm text-muted-foreground">
            For dispatchers and fleet managers. Drivers sign in with the RouteWise driver app.
          </p>
          <LoginForm
            next={safeNext(next)}
            initialError={error ? loginErrorMessage(error, null) : undefined}
            demo={demoEnabled()}
          />
        </div>
        <p className="mt-6 text-sm text-muted-foreground">
          Trouble signing in? Contact your organisation&apos;s admin.
        </p>
      </main>
    </div>
  );
}
