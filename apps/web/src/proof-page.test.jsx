import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { ProofPage } from "./ProofPage";

vi.mock("./Assurance", () => ({ AnchorsPanel: () => null }));

test("manual verification shows progress and reports the outcome of a fresh check", async () => {
  const check = (count, broken = []) => ({ checked_at: "2026-12-04T17:35:12Z", chain_ok: !broken.length,
    total_records: count, signature_verified: count, broken_ids: broken });
  let resolveManual;
  const api = vi.fn()
    .mockResolvedValueOnce(check(7))
    .mockImplementationOnce(() => new Promise((resolve) => { resolveManual = resolve; }))
    .mockResolvedValueOnce(check(10, ["broken-receipt"]))
    .mockRejectedValueOnce(new Error("Proof service timed out."));
  render(<ProofPage api={api} proofs={[]} />);
  await screen.findByText("7 / 7");

  fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));
  expect(screen.getByRole("button", { name: "Verifying…" }).disabled).toBe(true);
  resolveManual(check(9));
  const success = await screen.findByRole("status", { name: "Chain verification result" });
  expect(within(success).getByText("Chain verified")).toBeTruthy();
  expect(within(success).getByText(/9\/9 links intact · 9\/9 signatures verified · Checked/)).toBeTruthy();
  expect(api).toHaveBeenLastCalledWith("/v1/proof/report", expect.objectContaining({ cache: "no-store" }));

  fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));
  const broken = await screen.findByRole("alert", { name: "Chain verification result" });
  expect(within(broken).getByText(/9\/10 links intact/)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));
  await screen.findByText("Could not verify the chain. Proof service timed out.");
  expect(screen.getByRole("button", { name: "Verify chain" }).disabled).toBe(false);
});
