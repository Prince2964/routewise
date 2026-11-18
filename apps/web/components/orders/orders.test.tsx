import type { OrderImport } from "@routewise/shared";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { formatDay, formatRupees, maskPhone, timeWindow, todayIST } from "@/lib/format";

import { PinBadge } from "./badges";
import { type UploadActions, UploadPanel } from "./upload-panel";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/orders",
  useSearchParams: () => new URLSearchParams("date=2026-11-19&upload=new"),
}));
// The real server actions module imports server-only code; the panel gets fakes here.
vi.mock("@/app/(app)/(content)/orders/actions", () => {
  const unused = () => {
    throw new Error("pass actions to the panel in tests");
  };
  return {
    getImport: unused,
    confirmMapping: unused,
    fixRow: unused,
    commitImport: unused,
    discardImport: unused,
    refreshOrders: unused,
  };
});

beforeEach(() => {
  router.replace.mockReset();
  router.refresh.mockReset();
});

const FIELDS = [
  { key: "externalRef", label: "Order ref", required: false, example: "ORD-1" },
  { key: "address", label: "Address", required: true, example: "A-12, Saket" },
  { key: "pincode", label: "Pincode", required: false, example: "110017" },
];

function job(overrides: Partial<OrderImport> = {}): OrderImport {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    filename: "orders.csv",
    fileKind: "csv",
    status: "staged",
    headers: ["AWB No.", "Full Address", "PIN"],
    sampleRows: [["AWB1000", "A-232, Block C, Saket", "110017"]],
    mapping: { externalRef: 0, address: 1, pincode: 2 },
    mappingSource: "auto",
    fields: FIELDS,
    deliveryDate: null,
    onDuplicate: "skip",
    totalRows: 60,
    validRows: 0,
    warningRows: 0,
    errorRows: 0,
    skippedRows: 0,
    existingRefs: 0,
    createdOrders: 0,
    updatedOrders: 0,
    unchangedOrders: 0,
    geocode: { total: 0, done: 0, cached: 0, new: 0, low: 0, approx: 0, failed: 0 },
    issues: [],
    error: null,
    createdAt: "2026-11-19T04:00:00Z",
    startedAt: null,
    finishedAt: null,
    ...overrides,
  };
}

const validated = job({
  status: "validated",
  validRows: 53,
  warningRows: 2,
  errorRows: 2,
  existingRefs: 3,
  issues: [
    { row: 9, field: "pincode", level: "error", message: "Pincode '11001' must be 6 digits", value: "11001" },
    { row: 21, field: "address", level: "error", message: "Customer address field is empty", value: "" },
    { row: 38, field: "address", level: "warning", message: "Same address as row 5", value: "x" },
  ],
});

function fakeActions(overrides: Partial<UploadActions> = {}): UploadActions {
  const ok = (data: OrderImport) => Promise.resolve({ ok: true as const, data });
  return {
    getImport: vi.fn(() => ok(validated)),
    confirmMapping: vi.fn(() => ok(validated)),
    fixRow: vi.fn(() => ok(validated)),
    commitImport: vi.fn(() => ok(job({ status: "queued" }))),
    discardImport: vi.fn(() => Promise.resolve({ ok: true as const, data: null })),
    refreshOrders: vi.fn(() => Promise.resolve()),
    ...overrides,
  } as UploadActions;
}

describe("formatting", () => {
  it("formats rupees from paise with Indian grouping", () => {
    expect(formatRupees(125000)).toBe("₹1,250");
    expect(formatRupees(125050)).toBe("₹1,250.50");
    expect(formatRupees(1234567800)).toBe("₹1,23,45,678");
  });

  it("masks phones for lists", () => {
    expect(maskPhone("+919811044210")).toBe("+91 98••• 44210");
    expect(maskPhone(null)).toBe("");
  });

  it("puts delivery windows on one line", () => {
    expect(timeWindow(9 * 3600, 12 * 3600)).toBe("09:00–12:00");
    expect(timeWindow(null, null)).toBe("Any time");
  });

  it("uses India's date", () => {
    expect(todayIST(new Date("2026-11-18T20:00:00Z"))).toBe("2026-11-19"); // 01:30 IST
    expect(formatDay("2026-11-19")).toBe("Thu, 19 Nov");
  });

  it("labels pins with text, not colour alone", () => {
    render(<PinBadge status="pincode_fallback" />);
    expect(screen.getByText("Approx.")).toHaveAttribute("title", expect.stringMatching(/pincode/));
  });
});

describe("UploadPanel", () => {
  it("shows the suggested mapping with sample values and confirms it", async () => {
    const actions = fakeActions();
    render(<UploadPanel initial={job()} defaultDate="2026-11-19" actions={actions} />);
    expect(screen.getByRole("combobox", { name: "Address" })).toHaveTextContent("Full Address");
    expect(screen.getByText("e.g. A-232, Block C, Saket")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Check rows" }));
    expect(actions.confirmMapping).toHaveBeenCalledWith(
      job().id,
      { externalRef: 0, address: 1, pincode: 2 },
      "2026-11-19",
    );
    expect(await screen.findByTestId("valid-count")).toHaveTextContent("55 valid");
  });

  it("lists row-numbered errors to fix in place or skip", async () => {
    const actions = fakeActions();
    render(<UploadPanel initial={validated} defaultDate="2026-11-19" actions={actions} />);
    const user = userEvent.setup();
    expect(screen.getByTestId("error-count")).toHaveTextContent("2 errors");

    const row9 = screen.getByTestId("issue-row-9");
    expect(row9).toHaveTextContent("Row 9");
    const input = within(row9).getByLabelText("Pincode");
    expect(input).toHaveValue("11001");
    await user.clear(input);
    await user.type(input, "110001");
    await user.click(within(row9).getByRole("button", { name: "Save" }));
    expect(actions.fixRow).toHaveBeenCalledWith(validated.id, 9, { values: { pincode: "110001" } });

    await user.click(within(screen.getByTestId("issue-row-21")).getByRole("button", { name: "Skip row" }));
    expect(actions.fixRow).toHaveBeenCalledWith(validated.id, 21, { skip: true });
  });

  it("asks what to do with existing orders and imports", async () => {
    const actions = fakeActions();
    render(<UploadPanel initial={validated} defaultDate="2026-11-19" actions={actions} pollMs={5} />);
    const user = userEvent.setup();
    expect(screen.getByText("3 orders already in RouteWise")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Update them/ }));
    await user.click(screen.getByRole("button", { name: "Import 55 valid rows" }));
    expect(actions.commitImport).toHaveBeenCalledWith(validated.id, "update");
  });

  it("polls progress until done, then refreshes the list", async () => {
    const running = job({
      status: "geocoding",
      createdOrders: 55,
      geocode: { total: 54, done: 27, cached: 10, new: 17, low: 0, approx: 0, failed: 0 },
    });
    const done = job({
      status: "done",
      createdOrders: 55,
      geocode: { total: 54, done: 54, cached: 10, new: 42, low: 1, approx: 2, failed: 0 },
    });
    const actions = fakeActions({ getImport: vi.fn(() => Promise.resolve({ ok: true as const, data: done })) });
    render(<UploadPanel initial={running} defaultDate="2026-11-19" actions={actions} pollMs={5} />);
    expect(screen.getByRole("progressbar", { name: "Placing pins" })).toHaveAttribute("aria-valuenow", "50");
    expect(await screen.findByTestId("import-done")).toHaveTextContent("55 orders added");
    expect(screen.getByRole("link", { name: "Review 3 pins" })).toHaveAttribute(
      "href",
      "/orders?date=2026-11-19&tab=needs_review",
    );
    expect(actions.refreshOrders).toHaveBeenCalled();
    expect(router.refresh).toHaveBeenCalled();
  });

  it("shows a failed step as an alert", async () => {
    const actions = fakeActions({
      confirmMapping: vi.fn(() =>
        Promise.resolve({ ok: false as const, code: "validation_error", message: "Map the Address column", fieldErrors: {} }),
      ),
    });
    render(<UploadPanel initial={job()} defaultDate="2026-11-19" actions={actions} />);
    await act(async () => {
      await userEvent.setup().click(screen.getByRole("button", { name: "Check rows" }));
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Map the Address column");
  });
});
