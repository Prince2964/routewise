import { act, render, screen } from "@testing-library/react-native";

import i18n from "../i18n";
import { DevApiBanner } from "./DevApiBanner";

const build = { commit: "23b68e6", commitTime: "2026-11-24T18:00:00+05:30" };

function health(commit: string, commitTime: string | null) {
  return jest.fn(async () => new Response(JSON.stringify({ status: "ok", version: "0.1.0", commit, commitTime }))) as unknown as typeof fetch;
}

beforeEach(async () => {
  await act(() => i18n.changeLanguage("en"));
});

test("dev: warns when the API runs an older commit", async () => {
  const fetchImpl = health("7424f03", "2026-11-24T09:00:00+05:30");
  await render(<DevApiBanner dev build={build} baseUrl="http://api.test/" fetchImpl={fetchImpl} />);
  expect(await screen.findByTestId("dev-api-behind")).toHaveTextContent(
    /Dev: the API runs 7424f03, from before the latest API change \(23b68e6\)\. Run pnpm dev:up\.$/,
  );
  expect(fetchImpl).toHaveBeenCalledWith("http://api.test/health");
});

test("dev, same commit: nothing", async () => {
  const fetchImpl = health("23b68e6", build.commitTime);
  await render(<DevApiBanner dev build={build} baseUrl="http://api.test" fetchImpl={fetchImpl} />);
  await act(async () => undefined);
  expect(screen.queryByTestId("dev-api-behind")).toBeNull();
});

test("a release build never asks", async () => {
  const fetchImpl = health("7424f03", "2026-11-24T09:00:00+05:30");
  await render(<DevApiBanner dev={false} build={build} baseUrl="http://api.test" fetchImpl={fetchImpl} />);
  await act(async () => undefined);
  expect(fetchImpl).not.toHaveBeenCalled();
  expect(screen.queryByTestId("dev-api-behind")).toBeNull();
});
