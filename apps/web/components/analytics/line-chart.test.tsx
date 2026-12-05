import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LineChart, niceTicks } from "./line-chart";

const points = (...v: (number | null)[]) => v.map((value, i) => ({ date: `2026-11-0${i + 1}`, value }));

describe("niceTicks", () => {
  it("steps in round numbers that cover the range", () => {
    expect(niceTicks(0, 23)).toEqual([0, 10, 20, 30]);
    expect(niceTicks(80, 100)).toEqual([80, 85, 90, 95, 100]);
    expect(niceTicks(5, 5)).toEqual([5, 5.25, 5.5, 5.75, 6]);
  });
});

describe("LineChart", () => {
  const series = [
    { name: "Planned", stroke: "stroke-chart-1", swatch: "bg-chart-1", points: points(20, null, 22) },
    { name: "Actual", stroke: "stroke-chart-2", swatch: "bg-chart-2", dashed: true, points: points(21, null, 23) },
  ];

  it("has a legend, and a table of the same numbers for screen readers", () => {
    render(<LineChart label="Km per day" unit="km" minY={0} series={series} />);
    const table = screen.getByRole("table", { name: "Km per day" });
    const rows = within(table).getAllByRole("row");
    expect(rows.map((r) => r.textContent)).toEqual([
      "DatePlannedActual",
      "1 Nov 20262021",
      "2 Nov 2026no datano data",
      "3 Nov 20262223",
    ]);
  });

  it("reads each day with the arrow keys", () => {
    render(<LineChart label="Km per day" unit="km" series={series} />);
    const chart = screen.getByRole("img", { name: /Km per day/ });
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(screen.getByRole("status")).toHaveTextContent("1 Nov 2026Planned20Actual21");
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(screen.getByRole("status")).toHaveTextContent("2 Nov 2026Planned–Actual–");
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(screen.getByRole("status")).toHaveTextContent("1 Nov");
    fireEvent.blur(chart);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("formats percentages", () => {
    render(<LineChart label="On time" unit="percent" series={[{ ...series[0], points: points(95.25) }]} />);
    fireEvent.keyDown(screen.getByRole("img"), { key: "ArrowRight" });
    expect(screen.getByRole("status")).toHaveTextContent("95.3%");
  });
});
