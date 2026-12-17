import { describe, expect, it } from "vitest";
import { needsFollowUp, patchOutcome } from "./patchStatus";

describe("patchOutcome", () => {
  it.each([
    [{ status: "failed", verification: "" }, "Install failed"],
    [{ status: "failed", verification: "still_offered" }, "Failed: still needed after install"],
    [{ status: "installed", verification: "awaiting_rescan" }, "Installed, waiting for rescan"],
    [{ status: "installed", verification: "reboot_pending" }, "Restart needed to finish"],
    [{ status: "installed", verification: "confirmed" }, "Installed, confirmed by rescan"],
    [{ status: "installed" }, "Installed"],
  ])("%o -> %s", (patch, label) => expect(patchOutcome(patch).label).toBe(label));

  it("keeps unconfirmed installs in the outstanding list", () => {
    expect(needsFollowUp({ status: "installed", verification: "reboot_pending" })).toBe(true);
    expect(needsFollowUp({ status: "installed", verification: "confirmed" })).toBe(false);
  });
});
