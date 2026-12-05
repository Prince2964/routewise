import type { OrgSettings } from "@routewise/shared";
import type { Metadata } from "next";

import { PageHeader } from "@/components/rw/page-header";
import { RetentionForm } from "@/components/settings/retention-form";
import { apiGet, requireSession } from "@/lib/session";

import { saveOrgSettings } from "./actions";

export const metadata: Metadata = { title: "Settings" };

export default async function Page() {
  const [me, settings] = await Promise.all([requireSession(), apiGet<OrgSettings>("/v1/org/settings")]);
  return (
    <>
      <PageHeader title="Settings" subtitle={me.org.name} />
      <section aria-labelledby="retention" className="mt-6 max-w-2xl rounded-xl bg-card p-5 shadow-card sm:p-6">
        <h2 id="retention" className="text-base font-semibold">
          Data retention
        </h2>
        <p className="mt-1 mb-5 text-sm text-muted-foreground">
          Location and delivery photos are personal data (DPDP Act 2023). They are deleted every night once they are
          older than these periods.
        </p>
        <RetentionForm initial={settings} canEdit={me.user.role === "org_admin"} save={saveOrgSettings} />
      </section>
    </>
  );
}
