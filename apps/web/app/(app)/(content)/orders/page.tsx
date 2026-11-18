import type { Order, OrderImport, OrderList, OrderTab, PincodeInfo } from "@routewise/shared";
import { ClipboardList, Upload } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { OrderTabs } from "@/components/orders/order-tabs";
import { OrdersTable } from "@/components/orders/orders-table";
import { OrdersToolbar, TemplateMenu } from "@/components/orders/orders-toolbar";
import { Pagination } from "@/components/orders/pagination";
import { ReviewSide } from "@/components/orders/review-side";
import { UploadSide } from "@/components/orders/upload-side";
import { EmptyState } from "@/components/rw/empty-state";
import { PageHeader } from "@/components/rw/page-header";
import { Button } from "@/components/ui/button";
import { ApiFailure } from "@/lib/api";
import { formatDay, plural, todayIST } from "@/lib/format";
import { apiGet, loadDepots } from "@/lib/session";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Orders" };

type Params = {
  date?: string;
  tab?: string;
  q?: string;
  page?: string;
  upload?: string;
  review?: string;
  depot?: string;
};

const FLAGGED = new Set(["low_confidence", "pincode_fallback", "failed"]);

function notFoundIsNull<T>(e: unknown): T | null {
  if (e instanceof ApiFailure && e.status === 404) return null;
  throw e;
}

const TABS: OrderTab[] = ["all", "needs_review", "unassigned", "delivered", "failed"];
const PAGE_SIZE = 25;
const UUID = /^[0-9a-f-]{36}$/i;

function href(sp: Params, changes: Partial<Record<keyof Params, string | null>>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...sp, ...changes })) if (v) p.set(k, v);
  const qs = p.toString();
  return qs ? `/orders?${qs}` : "/orders";
}

export default async function Page({ searchParams }: { searchParams: Promise<Params> }) {
  const sp = await searchParams;
  const today = todayIST();
  const date = sp.date && /^\d{4}-\d{2}-\d{2}$/.test(sp.date) ? sp.date : today;
  const tab = TABS.includes(sp.tab as OrderTab) ? (sp.tab as OrderTab) : "all";
  const page = Math.max(1, Number.parseInt(sp.page ?? "1", 10) || 1);

  const query = new URLSearchParams({ date, tab, page: String(page), pageSize: String(PAGE_SIZE) });
  if (sp.q?.trim()) query.set("q", sp.q.trim());
  const uploadId = sp.upload && UUID.test(sp.upload) ? sp.upload : null;
  const reviewId = sp.review && UUID.test(sp.review) ? sp.review : null;
  const [orders, depots, job, reviewed] = await Promise.all([
    apiGet<OrderList>(`/v1/orders?${query}`),
    loadDepots(),
    uploadId
      ? apiGet<OrderImport>(`/v1/imports/${uploadId}`).catch((e: unknown) => {
          if (e instanceof ApiFailure && e.status === 404) return null; // expired or discarded
          throw e;
        })
      : null,
    reviewId ? apiGet<Order>(`/v1/orders/${reviewId}`).catch(notFoundIsNull<Order>) : null,
  ]);
  const reviewPincode = reviewed?.address.pincode
    ? await apiGet<PincodeInfo>(`/v1/pincodes/${reviewed.address.pincode}`).catch(
        notFoundIsNull<PincodeInfo>,
      )
    : null;
  // "Next flagged": the next order on this page whose pin needs review.
  const flagged = orders.items.filter((o) => FLAGGED.has(o.address.geocodeStatus));
  const at = reviewed ? flagged.findIndex((o) => o.id === reviewed.id) : -1;
  const next = flagged.find((o, i) => i > at && o.id !== reviewed?.id) ?? null;
  const reviewing = reviewed !== null;
  const depot = depots.find((d) => d.id === sp.depot);
  const uploading = Boolean(sp.upload) && !reviewing;

  return (
    <>
      <PageHeader
        title="Orders"
        subtitle={[formatDay(date), depot?.name, plural(orders.counts.all, "order")]
          .filter(Boolean)
          .join(" · ")}
        actions={
          <>
            <TemplateMenu />
            <Button asChild>
              <Link href={href(sp, { upload: "new" })}>
                <Upload aria-hidden />
                Upload orders
              </Link>
            </Button>
          </>
        }
      />
      <div className="mt-5">
        <OrderTabs current={tab} counts={orders.counts} hrefFor={(t) => href(sp, { tab: t === "all" ? null : t, page: null })} />
      </div>
      <div className="mt-4">
        <OrdersToolbar date={date} today={today} />
      </div>
      <div
        className={cn(
          "mt-5 grid items-start gap-6",
          (uploading || reviewing) && "lg:grid-cols-[minmax(0,1fr)_400px]",
        )}
      >
        <section aria-label="Order list" className="overflow-x-auto rounded-xl bg-card shadow-card">
          {orders.items.length > 0 ? (
            <>
              <OrdersTable
                orders={orders.items}
                selectedId={reviewed?.id ?? null}
                reviewHref={(o) => href(sp, { review: o.id, upload: null })}
              />
              <Pagination
                page={orders.page}
                pageSize={orders.pageSize}
                total={orders.total}
                hrefFor={(p) => href(sp, { page: p === 1 ? null : String(p) })}
              />
            </>
          ) : orders.counts.all === 0 && !sp.q ? (
            <EmptyState
              icon={ClipboardList}
              title={`No orders for ${formatDay(date)}`}
              description="Upload a CSV or Excel file of the day's orders. Download the template to see the columns we read."
              action={
                <Button asChild>
                  <Link href={href(sp, { upload: "new" })}>
                    <Upload aria-hidden />
                    Upload orders
                  </Link>
                </Button>
              }
            />
          ) : (
            <EmptyState
              icon={ClipboardList}
              title="No orders match"
              description="Try another view or search."
              action={
                <Button asChild variant="outline">
                  <Link href={href(sp, { tab: null, q: null, page: null })}>Show all orders</Link>
                </Button>
              }
            />
          )}
        </section>
        <UploadSide open={uploading} job={job} defaultDate={date} />
        <ReviewSide
          order={reviewed}
          pincode={reviewPincode}
          nextHref={next ? href(sp, { review: next.id, upload: null }) : null}
        />
      </div>
    </>
  );
}
