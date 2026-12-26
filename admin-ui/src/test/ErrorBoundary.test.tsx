import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ErrorBoundary } from "../components/ErrorBoundary";

it("offers a reload instead of a white page", () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const Broken = () => {
    throw new Error("chunk is gone");
  };
  render(<ErrorBoundary><Broken /></ErrorBoundary>);
  expect(screen.getByRole("button", { name: "Reload the page" })).toBeInTheDocument();
  vi.restoreAllMocks();
});
