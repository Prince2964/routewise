"""Writes orders_delhi_ncr.csv and .xlsx: about 60 synthetic Delhi NCR orders, deliberately
messy, for the import tests and the Playwright suites. Names and phone numbers are invented
(phones are 90000-series). Run from api/:  python tests/fixtures/make_orders_fixture.py

Deliberate problems (row numbers as in the spreadsheet, header = row 1):
  row 9   pincode '11001'             -> error (6 digits)
  row 14  window 3pm-1pm              -> error (ends before it starts)
  row 21  empty address               -> error
  row 27  phone '98765'               -> error
  row 33  AWB repeats row 4           -> error
  row 38  same address as row 5       -> warning
  row 44  no pincode anywhere         -> warning
  row 50  "[low]" marker              -> low-confidence pin with the fake geocoder
  row 56  "[fail]" marker, pin 110017 -> pincode fallback with the fake geocoder
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
HEADERS = ["AWB No.", "Consignee", "Mobile No.", "Full Address", "Landmark", "PIN", "Qty",
           "Amount to Collect (Rs)", "Slot", "Delivery Date", "Remarks"]  # fmt: skip

# (locality, landmark, pincode); each row gets its own house number in one of the styles below.
LOCALITIES = [
    ("Block C, Saket", "Near PVR Anupam", "110017"),
    ("Gali no 3, Lajpat Nagar-IV", "Nr Shiv Mandir", "110024"),
    ("Tower B, Sec-18, Noida", "Opp. Atta Market", "201301"),
    ("DLF Ph 3, Gurgaon", "", "122002"),
    ("Safdarjung Enclave", "Behind Kamal Cinema", "110029"),
    ("Kalkaji Ext.", "nr metro stn", "110019"),
    ("Pocket 2, Sector 12, Dwarka", "", "110075"),
    ("Greater Kailash Part-1", "M Block Mkt", "110048"),
    ("Mayur Vihar Ph-1", "Near Samachar Apts", "110091"),
    ("Rajouri Garden", "Main Market", "110027"),
    ("Sector 9, Rohini", "Opp. DC Chowk", "110085"),
    ("Raj Nagar Extn, Ghaziabad", "", "201010"),
    ("Vasant Kunj, Sector C", "", "110070"),
    ("Preet Vihar", "Near Metro Pillar 101", "110092"),
    ("Connaught Place", "Outer Circle", "110001"),
]
HOUSES = ["A-{n}", "H.No {n}", "Flat {n}", "{L}-{n}/{m}", "Plot {n}", "{n}, 2nd floor",
          "B {m}/{n}", "Shop {m}", "U-{m}/{n}"]  # fmt: skip
NAMES = ["Neha Gupta", "Rohit Malhotra", "Farhan Ali", "Priya Nair", "Gurpreet Kaur",
         "Anil Bansal", "Vikram Mehra", "Sunita Rao", "Rajesh Khanna", "Kavita Sharma",
         "Amitabh Sen", "Pooja Varma", "Imran Qureshi", "Meena Iyer", "Sanjay Chauhan",
         "Divya Kapoor", "Harish Joshi", "Ritu Agarwal", "Mohit Saini", "Anjali Das"]  # fmt: skip
CODS = ["Rs.1,250/-", "₹890", "prepaid", "", "1250.50", "2100", "0", "Rs 640", "1,850", "-"]
SLOTS = ["10am-12pm", "10:00-12:00", "2-5pm", "1000-1300", "", "11 AM to 2 PM", "9:30-11:30",
         "12pm-3pm", "4-7pm", "Any time"]  # fmt: skip
DATES = ["", "", "", "19/11/2026", "19-11-26"]


def rows() -> list[list[str]]:
    rnd = random.Random(11)
    out = []
    for i in range(60):
        n = i + 2  # spreadsheet row number
        locality, landmark, pin = LOCALITIES[i % len(LOCALITIES)]
        house = HOUSES[i % len(HOUSES)].format(
            n=rnd.randrange(1, 400), m=rnd.randrange(1, 30), L="ABCDEFGHJK"[rnd.randrange(10)]
        )
        addr = f"{house}, {locality}"
        # Vary the spelling so the address book sees the same place written differently.
        if i % 4 == 1:
            addr = addr.replace("Sector", "Sec").replace("Phase", "Ph")
        if i % 5 == 2 and pin:
            addr, pin = f"{addr}, Delhi {pin}", ""  # pincode only inside the address
        phone = f"90000 {rnd.randrange(10000, 99999)}"
        if i % 3 == 0:
            phone = "+91-" + phone.replace(" ", "")
        row = [f"AWB{1000 + i}", NAMES[i % len(NAMES)], phone, addr, landmark, pin,
               str(1 + i % 4) if i % 6 else "", CODS[i % len(CODS)], SLOTS[i % len(SLOTS)],
               DATES[i % len(DATES)], "Call before delivery" if i % 7 == 0 else ""]  # fmt: skip
        if n == 9:
            row[5] = "11001"
        if n == 14:
            row[8] = "3pm-1pm"
        if n == 21:
            row[3], row[4], row[5] = "", "", ""
        if n == 27:
            row[2] = "98765"
        if n == 33:
            row[0] = out[2][0]  # row 4's AWB
        if n == 38:
            row[3], row[4], row[5] = out[3][3], out[3][4], out[3][5]  # row 5's address
        if n == 44:
            row[3], row[5] = "House 12, Shanti Colony", ""
        if n == 50:
            row[3] = f"{row[3]} [low]"
        if n == 56:
            row[3], row[5] = "Old building behind the water tank [fail]", "110017"
        out.append(row)
    return out


def main() -> None:
    data = rows()
    with open(HERE / "orders_delhi_ncr.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADERS)
        w.writerows(data)

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(HEADERS)
    for r in data:
        cells: list[object] = list(r)
        if r[5].isdigit():
            cells[5] = int(r[5])  # Excel users type pincodes as numbers
        ws.append(cells)
    wb.save(HERE / "orders_delhi_ncr.xlsx")


if __name__ == "__main__":
    main()
