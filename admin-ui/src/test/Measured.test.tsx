import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { Measured } from "../components/public/Measured";

it("shows each measured figure with a link to its test", () => {
  render(<Measured />);
  const figures = within(screen.getByRole("list", { name: "Figures" })).getAllByRole("listitem");
  expect(figures.map((figure) => figure.textContent)).toEqual([
    "12,001 of 12,001requests answered at 400 a second",
    "+2.0 msadded by the gateway at the median",
    "1,501 of 1,501requests answered while a provider was killed",
    "21 suntil the server rolled back a broken release",
  ]);
  for (const figure of figures) {
    expect(within(figure).getByRole("link").getAttribute("href")).toMatch(/\/docs\/[\w-]+\.md#./);
  }
});

it("puts the time without the gateway next to the time with it", () => {
  render(<Measured />);
  const steps = within(screen.getByRole("region", { name: "With and without the gateway" })).getAllByRole("listitem");
  expect(steps.map((step) => step.textContent)).toContain(
    "400 requests a secondstraight to the provider: 21.5 msthrough the gateway: 23.5 ms",
  );
});

it("says where the limit of one process is", () => {
  render(<Measured />);
  expect(screen.getByText(/At 500 a second one process was full/)).toHaveTextContent("It answered 8,292 of 14,421 requests");
});
