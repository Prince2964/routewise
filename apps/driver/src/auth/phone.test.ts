import { formatPhone, toE164 } from "./phone";

describe("toE164", () => {
  test.each([
    ["9000000001", "+919000000001"],
    ["90000 00001", "+919000000001"],
    ["+91 90000-00001", "+919000000001"],
    ["919000000001", "+919000000001"],
    ["09000000001", "+919000000001"],
    ["6000000000", "+916000000000"],
  ])("%s -> %s", (input, out) => expect(toE164(input)).toBe(out));

  test.each(["", "12345", "5876543210", "90000000011", "+1 415 555 0100", "abcdefghij"])(
    "rejects %p",
    (input) => expect(toE164(input)).toBeNull(),
  );
});

test("formatPhone groups an Indian number and leaves others alone", () => {
  expect(formatPhone("+919000000001")).toBe("+91 90000 00001");
  expect(formatPhone("+14155550100")).toBe("+14155550100");
});
