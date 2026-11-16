import type { Route } from "@routewise/shared";
import { Button } from "@/components/ui/button";

const routes: Route[] = [];

export default function HomePage() {
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-16">
      <h1 className="text-3xl font-semibold tracking-tight">RouteWise</h1>
      <p className="text-muted-foreground">
        Plan, optimize and dispatch delivery routes. {routes.length} routes planned.
      </p>
      <div>
        <Button>Plan routes</Button>
      </div>
    </main>
  );
}
