import { formatPhone, toE164 } from "./phone";

describe("toE164", () => {
  test.each([
    ["9876543210", "+919876543210"],
    ["98765 43210", "+919876543210"],
    ["+91 98765-43210", "+919876543210"],
    ["919876543210", "+919876543210"],
    ["09876543210", "+919876543210"],
    ["6000000000", "+916000000000"],
  ])("%s -> %s", (input, out) => expect(toE164(input)).toBe(out));

  test.each(["", "12345", "5876543210", "98765432101", "+1 415 555 0100", "abcdefghij"])(
    "rejects %p",
    (input) => expect(toE164(input)).toBeNull(),
  );
});

test("formatPhone groups an Indian number and leaves others alone", () => {
  expect(formatPhone("+919876543210")).toBe("+91 98765 43210");
  expect(formatPhone("+14155550100")).toBe("+14155550100");
});
