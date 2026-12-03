import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { describe, it, expect, vi } from "vitest";
import { ProofBadge, HealthPill, DeviceCard, TicketRow } from "@proofos/ui";
import { ProofPage } from "./ProofPage";
import { deviceStatus, formatApiError, safeJsonParse } from "./shared";

describe("HealthPill", () => {
  it("renders the status label", () => {
    render(<HealthPill status="online" />);
    expect(screen.getByText("online")).toBeInTheDocument();
  });
});

describe("ProofBadge", () => {
  it("shows verified for true", () => {
    render(<ProofBadge verified={true} />);
    expect(screen.getByText(/verified/)).toBeInTheDocument();
  });
  it("shows unchecked for null (never 'invalid')", () => {
    render(<ProofBadge verified={null} />);
    expect(screen.getByText(/unchecked/)).toBeInTheDocument();
  });
});

describe("DeviceCard", () => {
  it("renders hostname and metrics", () => {
    render(
      <DeviceCard device={{ hostname: "ws-01", os: "Linux", ip: "10.0.0.1", status: "online", cpu: 10, disk: 20, mem: 30 }} />
    );
    expect(screen.getByText("ws-01")).toBeInTheDocument();
    expect(screen.getByText(/10\.0\.0\.1/)).toBeInTheDocument();
  });
});

describe("TicketRow", () => {
  it("renders the ticket title", () => {
    render(<TicketRow ticket={{ id: 1, title: "printer down", status: "open", priority: "high" }} />);
    expect(screen.getByText("printer down")).toBeInTheDocument();
  });
});

describe("shared helpers", () => {
  it("hides proxy HTML and derives device state from real heartbeat age", () => {
    expect(formatApiError(502, "/v1/tickets", { raw: "<!DOCTYPE html><h1>502</h1>" })).not.toMatch(/DOCTYPE|\/v1\/tickets/);
    expect(deviceStatus({ status: "online", last_seen: new Date().toISOString() })).toBe("awaiting agent");
    expect(deviceStatus({ status: "online", agent_version: "2.6.2", last_seen: new Date(Date.now() - 3600000).toISOString() })).toBe("offline");
  });
  it("formats FastAPI validation detail cleanly", () => {
    expect(formatApiError(422, "/v1/tickets", { detail: [{ loc: ["body", "title"], msg: "Field required" }] })).toBe(
      "422: title: Field required"
    );
    expect(formatApiError(403, "/v1/auth/users", { detail: "admin/manager only" })).toBe("403: admin/manager only");
  });

  it("parses JSON safely without throwing on malformed input", () => {
    expect(safeJsonParse('["dropbox"]', [])).toEqual(["dropbox"]);
    expect(safeJsonParse("{bad json", [])).toEqual([]);
  });
});

describe("ProofPage", () => {
  it("renders chain integrity, compliance breakdown, and verifies a receipt", async () => {
    const api = vi.fn(async (path) => {
      if (path === "/v1/proof/chain") return { count: 1, chain_ok: true, broken_ids: [] };
      if (path === "/v1/proof/report") {
        return {
          total_records: 1,
          chain_ok: true,
          signature_verified: 1,
          signature_invalid: 0,
          key_trust: "self-attested",
          frameworks: { soc2: { "CC8 Change & Incident Mgmt": 1 }, iso27001: {} },
          framework_prefixes: { soc2: ["ticket."], iso27001: ["ticket."] },
        };
      }
      if (path === "/v1/anchors") return { authorities: ["freetsa.org"], anchors: [] };
      if (path === "/v1/proof/verify/abc1234567890000") {
        return {
          id: "abc1234567890000",
          what: "ticket.created",
          verified: true,
          checks: { hash_matches_canonical: true, signature_valid: true },
          trust: { signing_key_id: "ed25519:proofos-1" },
        };
      }
      return {};
    });

    render(
      <ProofPage
        api={api}
        apiBase="http://localhost:8000"
        authToken="tok"
        canWrite={true}
        proofs={[{ id: "abc1234567890000", what: "ticket.created", payload_digest: "deadbeef1234567890abcdef" }]}
      />
    );

    await waitFor(() => expect(screen.getByText("Intact")).toBeInTheDocument());
    expect(screen.getByText("CC8 Change & Incident Mgmt")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "VERIFY" }));
    await waitFor(() => expect(screen.getByText("Verified")).toBeInTheDocument());
  });
});
