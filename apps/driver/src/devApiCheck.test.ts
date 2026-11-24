import { apiIsBehind } from "./devApiCheck";

const app = { commit: "23b68e6", commitTime: "2026-11-24T18:00:00+05:30" };

test("warns only when the API's commit is older than the app's", () => {
  expect(apiIsBehind(app, { commit: "7424f03", commitTime: "2026-11-24T09:00:00+05:30" })).toBe(true);
  expect(apiIsBehind(app, { commit: "23b68e6", commitTime: app.commitTime })).toBe(false);
  expect(apiIsBehind(app, { commit: "23b68e6-dirty", commitTime: app.commitTime })).toBe(false); // local edits
  expect(apiIsBehind(app, { commit: "9a9a9a9", commitTime: "2026-11-25T09:00:00+05:30" })).toBe(false); // API newer
});

test("an app-only change after the API's commit: the API is current, no warning", () => {
  // The latest API change is the commit the API runs; later commits touched only the app.
  const latestApiChange = { commit: "18c1090", commitTime: "2026-11-24T19:05:40+05:30" };
  expect(apiIsBehind(latestApiChange, { commit: "18c1090", commitTime: "2026-11-24T19:05:40+05:30" })).toBe(false);
});

test("nothing to compare: no warning", () => {
  expect(apiIsBehind(app, { commit: "unknown", commitTime: null })).toBe(false);
  expect(apiIsBehind(app, { commit: "7424f03" })).toBe(false); // an API from before commitTime existed
  expect(apiIsBehind({ commit: null, commitTime: null }, { commit: "7424f03", commitTime: app.commitTime })).toBe(false);
});
