import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RetentionForm } from "./retention-form";

const initial = { gpsRetentionDays: 90, podPhotoRetentionDays: 90 };

describe("RetentionForm", () => {
  it("saves both periods", async () => {
    const save = vi.fn().mockResolvedValue({ ok: true, data: { ...initial, gpsRetentionDays: 30 } });
    render(<RetentionForm initial={initial} canEdit save={save} />);
    fireEvent.change(screen.getByLabelText("GPS history"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ gpsRetentionDays: 30, podPhotoRetentionDays: 90 }));
  });

  it("checks the range before saving, and shows the API's field errors", async () => {
    const save = vi.fn().mockResolvedValue({
      ok: false,
      code: "validation_error",
      message: "bad",
      fieldErrors: { podPhotoRetentionDays: "Too long" },
    });
    render(<RetentionForm initial={initial} canEdit save={save} />);
    fireEvent.change(screen.getByLabelText("GPS history"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter a whole number of days from 1 to 3650.")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("GPS history"), { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Too long")).toBeInTheDocument();
    expect(screen.getByLabelText("Delivery photos")).toHaveAttribute("aria-invalid", "true");
  });

  it("is read-only for dispatchers", () => {
    render(<RetentionForm initial={initial} canEdit={false} save={vi.fn()} />);
    expect(screen.getByLabelText("GPS history")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.getByText("Only an org admin can change these.")).toBeInTheDocument();
  });
});
