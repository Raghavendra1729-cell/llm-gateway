import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { EmptyState } from "../components/EmptyState";

function stubClipboard(writeText: () => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
}

it("copies the code and says Copied", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  stubClipboard(writeText);
  render(<EmptyState code="curl x">Nothing yet</EmptyState>);
  await userEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(writeText).toHaveBeenCalledWith("curl x");
  expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
});

it("says Copy failed when the clipboard refuses", async () => {
  stubClipboard(vi.fn().mockRejectedValue(new Error("denied")));
  render(<EmptyState code="curl x">Nothing yet</EmptyState>);
  await userEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(await screen.findByRole("button", { name: "Copy failed" })).toBeInTheDocument();
});

it("shows no copy button without code", () => {
  render(<EmptyState>Nothing yet</EmptyState>);
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
