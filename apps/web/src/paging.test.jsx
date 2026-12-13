import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import usePaging from "./usePaging";

function List({ count }) {
  const [rows, pager] = usePaging(Array.from({ length: count }, (_, i) => <li key={i}>row {i + 1}</li>));
  return <><ul>{rows}</ul>{pager}</>;
}

afterEach(cleanup);

describe("usePaging", () => {
  it("shows one page and steps through the rest", () => {
    const view = render(<List count={120} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(50);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("101–120 of 120")).toBeTruthy();
    view.rerender(<List count={10} />);  // a search shrinks the list
    expect(screen.getAllByRole("listitem")).toHaveLength(10);
    expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
  });
});
