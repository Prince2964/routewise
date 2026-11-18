# Test fixtures

- `pincodes_test.csv`: **synthetic** pincode centroids for tests and CI, in the canonical
  format of `app/pincodes.py`. The coordinates are hand-picked approximations of each area,
  not taken from any dataset; don't use them for anything real. The real data is
  `api/data/pincodes.csv.gz` (GeoNames, CC BY 4.0).
- `orders_delhi_ncr.csv` / `.xlsx`: about 60 **synthetic** orders (invented names and phone
  numbers) with messy, real-style Delhi NCR addresses, deliberate errors and duplicates. Used
  by the import tests and the Playwright suites.
