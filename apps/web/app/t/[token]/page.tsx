// The customer's tracking page (#18): public, no login, linked from the texts the customer gets.
import type { TrackView } from "@routewise/shared";
import { Link2Off } from "lucide-react";
import type { Metadata } from "next";
import { headers } from "next/headers";

import { TrackViewPage } from "@/components/track/track-view";
import { ApiFailure, api } from "@/lib/api";

export const metadata: Metadata = {
  title: { absolute: "Track your delivery" },
  // The token is in the URL: keep it out of search engines and out of Referer headers (map tiles).
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

const TOKEN = /^[A-Za-z0-9_-]{22}$/;

function Gone({ title, text }: { title: string; text: string }) {
  return (
    <main className="mx-auto flex min-h-dvh max-w-xl flex-col items-center justify-center gap-3 px-4 text-center">
      <Link2Off aria-hidden className="size-8 text-muted-foreground" />
      <h1 className="text-xl font-bold">{title}</h1>
      <p className="text-muted-foreground">{text}</p>
    </main>
  );
}

export default async function Page({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  if (!TOKEN.test(token)) return <Gone title="Link not found" text="Check the link in your message." />;
  const forwarded = (await headers()).get("x-forwarded-for");
  try {
    const view = await api<TrackView>(`/v1/track/${token}`, { clientIp: forwarded?.split(",")[0].trim() || null });
    return <TrackViewPage token={token} initial={view} />;
  } catch (e) {
    if (e instanceof ApiFailure && e.status === 410) {
      return <Gone title="This link has expired" text="Tracking links stop working an hour after delivery, or a day after they were sent." />;
    }
    if (e instanceof ApiFailure && e.status === 404)
      return <Gone title="Link not found" text="Check the link in your message." />;
    if (e instanceof ApiFailure && e.status === 429)
      return <Gone title="Too many requests" text="Please try again in a minute." />;
    throw e;
  }
}
