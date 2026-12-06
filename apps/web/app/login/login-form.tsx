"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Eye, EyeOff, Loader2, Sparkles, TriangleAlert } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { postJson } from "@/lib/client-api";
import { loginErrorMessage } from "@/lib/login-errors";

const schema = z.object({
  email: z.string().trim().min(1, "Enter your work email").email("Enter a valid email address"),
  password: z.string().min(1, "Enter your password"),
});
type Values = z.infer<typeof schema>;

export function LoginForm({
  next,
  initialError,
  demo = false,
}: {
  next: string;
  initialError?: string;
  /** Show "Try the demo" (#119): the server has the demo dispatcher's credentials. */
  demo?: boolean;
}) {
  const router = useRouter();
  const [error, setError] = useState<string | undefined>(initialError);
  const [trying, setTrying] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "" },
  });

  /** Posts to a sign-in route; true once signed in (and on the way to `next`). */
  async function signIn(path: string, body: unknown): Promise<boolean> {
    setError(undefined);
    let res: Response;
    try {
      res = await postJson(path, body);
    } catch {
      setError(loginErrorMessage(undefined, null));
      return false;
    }
    if (res.ok) {
      router.replace(next);
      router.refresh();
      return true;
    }
    const data = (await res.json().catch(() => null)) as { error?: { code?: string } } | null;
    setError(loginErrorMessage(data?.error?.code, res.headers.get("retry-after")));
    return false;
  }

  async function onSubmit(values: Values) {
    await signIn("/api/auth/login", values);
  }

  async function tryDemo() {
    setTrying(true);
    // Stay "busy" once signed in: the page is about to change.
    if (!(await signIn("/api/auth/demo", {}))) setTrying(false);
  }

  const submitting = form.formState.isSubmitting;
  const busy = submitting || trying;
  return (
    <Form {...form}>
      <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-5">
        {error ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-lg bg-status-failed-bg px-3 py-2.5 text-sm text-status-failed"
          >
            <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
        ) : null}
        <FormField
          control={form.control}
          name="email"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Work email</FormLabel>
              <FormControl>
                <Input
                  type="email"
                  autoComplete="username"
                  placeholder="you@company.in"
                  className="h-10"
                  {...field}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="password"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Password</FormLabel>
              <div className="relative">
                <FormControl>
                  <Input
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    className="h-10 pr-11"
                    {...field}
                  />
                </FormControl>
                <button
                  type="button"
                  onClick={() => setShowPassword((s) => !s)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword}
                  className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md text-muted-foreground hover:text-foreground"
                >
                  {showPassword ? (
                    <EyeOff aria-hidden className="size-4" />
                  ) : (
                    <Eye aria-hidden className="size-4" />
                  )}
                </button>
              </div>
              <FormMessage />
            </FormItem>
          )}
        />
        <Button type="submit" className="h-10 w-full" disabled={busy}>
          {submitting ? <Loader2 aria-hidden className="animate-spin" /> : null}
          Sign in
        </Button>
        {demo ? (
          <div className="flex flex-col gap-3 border-t border-border pt-5">
            <Button
              type="button"
              variant="outline"
              className="h-10 w-full"
              disabled={busy}
              onClick={tryDemo}
              aria-describedby="try-demo-note"
            >
              {trying ? <Loader2 aria-hidden className="animate-spin" /> : <Sparkles aria-hidden />}
              Try the demo
            </Button>
            <p id="try-demo-note" className="text-center text-xs text-muted-foreground">
              A sample company with today&apos;s deliveries. Reset every night; don&apos;t enter real
              customer data.
            </p>
          </div>
        ) : null}
      </form>
    </Form>
  );
}
