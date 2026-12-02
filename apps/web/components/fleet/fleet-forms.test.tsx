import type { Driver, Vehicle } from "@routewise/shared";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ActionResult } from "@/lib/action-result";

import { DriverForm } from "./driver-form";
import { VehicleForm } from "./vehicle-form";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/vehicles",
  useSearchParams: () => new URLSearchParams("q=dl"),
}));
const toast = { success: vi.fn(), error: vi.fn() };
vi.mock("sonner", () => ({
  toast: { success: (m: string) => toast.success(m), error: (m: string) => toast.error(m) },
}));

beforeEach(() => {
  router.push.mockReset();
  toast.success.mockReset();
  toast.error.mockReset();
});

const DEPOT = { id: "dep-1", name: "Okhla Hub" };

const vehicle: Vehicle = {
  id: "veh-1",
  registrationNumber: "DL-1LA-1120",
  registrationUnusual: false,
  name: null,
  vehicleType: "Tata Ace Gold",
  capacity: 180,
  capacityKg: 750,
  depot: DEPOT,
  shiftStartS: 8 * 3600,
  shiftEndS: 20 * 3600,
  defaultDriver: { id: "drv-1", name: "Karan Mehta" },
  isActive: true,
  createdAt: "2026-03-12T05:00:00Z",
  updatedAt: "2026-03-12T05:00:00Z",
};

const driver: Driver = {
  id: "drv-1",
  userId: "usr-1",
  name: "Karan Mehta",
  phone: "+919000000004",
  licenceNumber: null,
  defaultVehicle: { id: "veh-1", registrationNumber: "DL-1LA-1120", vehicleType: "Tata Ace Gold" },
  depot: DEPOT,
  isActive: true,
  createdAt: "2026-03-12T05:00:00Z",
  updatedAt: "2026-03-12T05:00:00Z",
};

function ok<T>(data: T): ActionResult<T> {
  return { ok: true, data };
}

function failed(code: string, message: string, fieldErrors: Record<string, string> = {}) {
  return { ok: false as const, code, message, fieldErrors };
}

function renderVehicleForm(opts: { vehicle?: Vehicle | null; canDelete?: boolean } = {}) {
  const save = vi.fn().mockResolvedValue(ok({ ...vehicle, id: "veh-new" }));
  const remove = vi.fn().mockResolvedValue(ok(null));
  render(
    <VehicleForm
      vehicle={opts.vehicle ?? null}
      depots={[DEPOT]}
      drivers={[driver]}
      types={["Tata Ace Gold"]}
      canDelete={opts.canDelete ?? false}
      save={save}
      remove={remove}
    />,
  );
  return { save, remove, user: userEvent.setup() };
}

describe("VehicleForm", () => {
  it("validates before saving", async () => {
    const { save, user } = renderVehicleForm();
    await user.click(screen.getByRole("button", { name: "Add vehicle" }));
    expect(await screen.findByText("Enter a registration number")).toBeInTheDocument();
    expect(screen.getByText("Enter a whole number")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("Registration number"), "DL/1LA");
    await user.clear(screen.getByLabelText("Shift end"));
    await user.type(screen.getByLabelText("Shift end"), "07:00");
    await user.click(screen.getByRole("button", { name: "Add vehicle" }));
    expect(await screen.findByText("Use only letters, digits, spaces and hyphens")).toBeInTheDocument();
    expect(screen.getByText("The shift must end after it starts")).toBeInTheDocument();
  });

  it("shows how the registration will be saved, and sends the API's shape", async () => {
    const { save, user } = renderVehicleForm();
    await user.type(screen.getByLabelText("Registration number"), "dl 1la 1120");
    expect(screen.getByText("Saved as DL-1LA-1120")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Type"), "Tata Ace Gold");
    await user.type(screen.getByLabelText("Capacity units"), "180");
    await user.click(screen.getByRole("button", { name: "Add vehicle" }));

    expect(save).toHaveBeenCalledWith(null, {
      registrationNumber: "dl 1la 1120",
      vehicleType: "Tata Ace Gold",
      capacity: 180,
      capacityKg: null,
      depotId: null,
      shiftStartS: 8 * 3600,
      shiftEndS: 20 * 3600,
      defaultDriverId: null,
      isActive: true,
    });
    expect(toast.success).toHaveBeenCalledWith("Vehicle added");
    expect(router.push).toHaveBeenCalledWith("/vehicles?q=dl&id=veh-new");
  });

  it("warns about an unusual registration but still saves it", async () => {
    const { save, user } = renderVehicleForm();
    await user.type(screen.getByLabelText("Registration number"), "TEMP 4521");
    expect(screen.getByTestId("registration-warning")).toHaveTextContent(
      "Unusual format — please double-check",
    );
    await user.type(screen.getByLabelText("Capacity units"), "50");
    await user.click(screen.getByRole("button", { name: "Add vehicle" }));
    expect(save).toHaveBeenCalledOnce();
  });

  it("edits an existing vehicle and shows server errors under the field", async () => {
    const { save, user } = renderVehicleForm({ vehicle });
    expect(screen.getByLabelText("Registration number")).toHaveValue("DL-1LA-1120");
    expect(screen.getByLabelText("Capacity kg")).toHaveValue("750");
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();

    save.mockResolvedValueOnce(
      failed("conflict", "x", { registrationNumber: "A vehicle with this registration number already exists" }),
    );
    await user.click(screen.getByRole("switch", { name: "Active" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(save).toHaveBeenCalledWith("veh-1", expect.objectContaining({ isActive: false, depotId: "dep-1", defaultDriverId: "drv-1" }));
    expect(
      await screen.findByText("A vehicle with this registration number already exists"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Registration number")).toHaveAttribute("aria-invalid", "true");
    expect(router.push).not.toHaveBeenCalled();
  });

  it("shows other failures as an alert", async () => {
    const { save, user } = renderVehicleForm({ vehicle });
    save.mockResolvedValueOnce(failed("service_unavailable", "Can't reach RouteWise right now."));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach RouteWise right now.");
  });

  it("lets admins delete, and explains when a vehicle is in use", async () => {
    const { remove, user } = renderVehicleForm({ vehicle, canDelete: true });
    remove.mockResolvedValueOnce(failed("in_use", "x"));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete vehicle" }));
    expect(remove).toHaveBeenCalledWith("veh-1");
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Turn off Active instead"));
  });
});

function renderDriverForm(current: Driver | null = null) {
  const save = vi.fn().mockResolvedValue(ok({ ...driver, id: "drv-new" }));
  const remove = vi.fn().mockResolvedValue(ok(null));
  render(<DriverForm driver={current} vehicles={[vehicle]} canDelete save={save} remove={remove} />);
  return { save, remove, user: userEvent.setup() };
}

describe("DriverForm", () => {
  it("validates name and phone", async () => {
    const { save, user } = renderDriverForm();
    await user.type(screen.getByLabelText("Phone"), "12345");
    await user.click(screen.getByRole("button", { name: "Add driver" }));
    expect(await screen.findByText("Enter a name")).toBeInTheDocument();
    expect(screen.getByText("Enter a 10-digit mobile number")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
  });

  it("adds a driver", async () => {
    const { save, user } = renderDriverForm();
    await user.type(screen.getByLabelText("Name"), "Rahul Saini");
    await user.type(screen.getByLabelText("Phone"), "90000 00006");
    await user.type(screen.getByLabelText("Driving licence number"), "dl-0420");
    await user.click(screen.getByRole("button", { name: "Add driver" }));
    expect(save).toHaveBeenCalledWith(null, {
      name: "Rahul Saini",
      phone: "90000 00006",
      licenceNumber: "dl-0420",
      defaultVehicleId: null,
      isActive: true,
    });
    expect(router.push).toHaveBeenCalledWith("/vehicles?q=dl&id=drv-new");
  });

  it("shows a phone conflict under the phone field", async () => {
    const { save, user } = renderDriverForm(driver);
    expect(screen.getByLabelText("Phone")).toHaveValue("+91 90000 00004");
    save.mockResolvedValueOnce(failed("conflict", "x", { phone: "This phone number is already registered" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("This phone number is already registered")).toBeInTheDocument();
    expect(screen.getByLabelText("Phone")).toHaveAttribute("aria-invalid", "true");
  });

  it("deactivates a driver", async () => {
    const { save, user } = renderDriverForm(driver);
    await user.click(screen.getByRole("switch", { name: "Active" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(save).toHaveBeenCalledWith(
      "drv-1",
      expect.objectContaining({ isActive: false, defaultVehicleId: "veh-1" }),
    );
  });
});
