import React from "react";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { page, part, preloadPages } from "./loadPage";

const Hello = ({ name }) => <p>Hello {name}</p>;
beforeEach(() => vi.useFakeTimers());
afterEach(() => { cleanup(); vi.useRealTimers(); });
const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

test("a screen loads once, then shows at once", async () => {
  const load = vi.fn(async () => ({ Hello }));
  const Page = page(load, "Hello", { background: false });
  const first = render(<Page name="Ada" />);
  expect(screen.getByRole("status")).toHaveTextContent("Loading…");
  await settle();
  expect(screen.getByText("Hello Ada")).toBeInTheDocument();
  first.unmount();
  render(<Page name="Bo" />);
  expect(screen.getByText("Hello Bo")).toBeInTheDocument();  // no waiting in between
  expect(load).toHaveBeenCalledTimes(1);
});

test("one dropped request is retried without the user noticing", async () => {
  const load = vi.fn().mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValue({ Hello });
  const Page = page(load, "Hello", { background: false });
  render(<Page name="Ada" />);
  await settle(800);
  expect(screen.getByText("Hello Ada")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a screen that cannot load says so, and Try again recovers", async () => {
  let online = false;
  const Page = part(async () => { if (!online) throw new TypeError("Failed to fetch"); return { Hello }; }, "Hello", { background: false });
  render(<Page name="Ada" />);
  await settle(800);
  expect(screen.getByRole("alert")).toHaveTextContent("did not load");
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  online = true;
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await settle(800);
  expect(screen.getByText("Hello Ada")).toBeInTheDocument();
});

test("the rest is fetched in the background, but not on a data-saving connection", async () => {
  const load = vi.fn(async () => ({ Hello }));
  part(load, "Hello");
  await preloadPages({ saveData: true });
  await preloadPages({ effectiveType: "slow-2g" });
  expect(load).not.toHaveBeenCalled();
  preloadPages({ effectiveType: "4g" });
  await settle(3000);
  expect(load).toHaveBeenCalledTimes(1);
});
