import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { DataTable } from "../components/DataTable";
import { useNewIds } from "../hooks/useNewIds";

const columns = [{ header: "Id", cell: (row: { id: string }) => row.id }];
function Harness({ ids }: { ids: string[] }) {
  const newKeys = useNewIds(ids);
  return <DataTable columns={columns} rows={ids.map((id) => ({ id }))} rowKey={(row) => row.id} newKeys={newKeys} />;
}
const flashed = () => screen.getAllByRole("row").filter((row) => row.hasAttribute("data-new")).map((row) => row.textContent);

it("flashes only the row that a poll put at the top", () => {
  const { rerender } = render(<Harness ids={["b", "c"]} />);
  expect(flashed()).toEqual([]);
  rerender(<Harness ids={["a", "b", "c"]} />);
  expect(flashed()).toEqual(["a"]);
  rerender(<Harness ids={["a", "b", "c"]} />);
  expect(flashed()).toEqual(["a"]);
});

it("does not flash rows appended at the end", () => {
  const { rerender } = render(<Harness ids={["a", "b"]} />);
  rerender(<Harness ids={["a", "b", "c", "d"]} />);
  expect(flashed()).toEqual([]);
});

it("does not flash when the list is replaced by a different one", () => {
  const { rerender } = render(<Harness ids={["a", "b"]} />);
  rerender(<Harness ids={["x", "y", "z"]} />);
  expect(flashed()).toEqual([]);
});

it("keeps a wide table and its screen-reader-only header inside its own scroll box", () => {
  const wide = [...columns, { header: "Actions", hideHeader: true, cell: () => "x" }];
  render(<DataTable columns={wide} rows={[{ id: "a" }]} rowKey={(row) => row.id} />);
  const box = screen.getByRole("table").parentElement!;
  expect(box).toHaveClass("overflow-x-auto", "relative");
  expect(box.querySelector(".sr-only")).toHaveTextContent("Actions");
});
