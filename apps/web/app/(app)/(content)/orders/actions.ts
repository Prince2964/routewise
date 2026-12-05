"use server";

import type { OrderAddress, OrderImport, OrdersChanged } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi, callApiGet } from "@/lib/server-action";

function isId(id: string): boolean {
  return /^[0-9a-f-]{36}$/i.test(id);
}

function check(id: string): void {
  if (!isId(id)) throw new Error("bad id");
}

export async function getImport(id: string): Promise<ActionResult<OrderImport>> {
  check(id);
  return callApiGet<OrderImport>(`/v1/imports/${id}`);
}

export async function confirmMapping(
  id: string,
  mapping: Record<string, number | null>,
  deliveryDate: string,
): Promise<ActionResult<OrderImport>> {
  check(id);
  return callApi<OrderImport>("PUT", `/v1/imports/${id}/mapping`, { mapping, deliveryDate });
}

export async function fixRow(
  id: string,
  row: number,
  change: { values?: Record<string, string>; skip?: boolean },
): Promise<ActionResult<OrderImport>> {
  check(id);
  if (!Number.isInteger(row) || row < 1) throw new Error("bad row");
  return callApi<OrderImport>("PATCH", `/v1/imports/${id}/rows/${row}`, change);
}

export async function commitImport(
  id: string,
  onDuplicate: "skip" | "update",
): Promise<ActionResult<OrderImport>> {
  check(id);
  return callApi<OrderImport>("POST", `/v1/imports/${id}/commit`, { onDuplicate });
}

export async function discardImport(id: string): Promise<ActionResult<null>> {
  check(id);
  return callApi<null>("DELETE", `/v1/imports/${id}`);
}

/** After an import finishes: refresh the orders list. */
export async function refreshOrders(): Promise<void> {
  revalidatePath("/orders");
}

/** Correct a pin: every order at this address, and future imports of it (this org only). */
export async function setPin(
  addressId: string,
  location: { lat: number; lng: number },
): Promise<ActionResult<OrderAddress>> {
  check(addressId);
  const result = await callApi<OrderAddress>("PATCH", `/v1/addresses/${addressId}/pin`, { location });
  if (result.ok) revalidatePath("/orders");
  return result;
}

function checkIds(ids: string[]): void {
  if (!Array.isArray(ids) || ids.length === 0 || ids.length > 500 || !ids.every(isId)) {
    throw new Error("bad ids");
  }
}

/** #80: move carried-over or failed orders to a delivery date (today or later). */
export async function replanOrders(ids: string[], deliveryDate: string): Promise<ActionResult<OrdersChanged>> {
  checkIds(ids);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(deliveryDate)) throw new Error("bad date");
  const result = await callApi<OrdersChanged>("POST", "/v1/orders/replan", { orderIds: ids, deliveryDate });
  if (result.ok) revalidatePath("/orders");
  return result;
}

/** #80: cancel carried-over or failed orders. */
export async function cancelOrders(ids: string[]): Promise<ActionResult<OrdersChanged>> {
  checkIds(ids);
  const result = await callApi<OrdersChanged>("POST", "/v1/orders/cancel", { orderIds: ids });
  if (result.ok) revalidatePath("/orders");
  return result;
}
