import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ConfirmAction } from "../components/ConfirmAction";

it("needs a second click to act and backs out with Escape", async () => {
  const onConfirm = vi.fn();
  render(<ConfirmAction label="Disable" accessibleLabel="Disable hf" question="Disable hf?" confirmLabel="Disable provider" onConfirm={onConfirm} />);
  await userEvent.click(screen.getByRole("button", { name: "Disable hf" }));
  expect(screen.getByRole("group", { name: "Disable hf?" })).toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Disable hf" })).toHaveFocus();
  expect(onConfirm).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Disable hf" }));
  await userEvent.click(screen.getByRole("button", { name: "Disable provider" }));
  expect(onConfirm).toHaveBeenCalledOnce();
});
