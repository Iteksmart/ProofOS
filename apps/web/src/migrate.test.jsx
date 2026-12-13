import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { describe, expect, it, vi } from "vitest";
import { MigratePage } from "./Migrate";

const api = (calls) => vi.fn(async (path, opts) => {
  calls.push([path, opts?.method || "GET", opts?.body]);
  if (path === "/v1/m365" && !opts) return { connections: [], setup: ["Create an app registration."] };
  if (path === "/v1/backups") return { repositories: [{ id: 1, name: "NAS" }] };
  if (path === "/v1/migrate/ninja/preview") return { devices_in_file: 2, devices_new: 2, devices_already_here: 0, customers: ["Acme"], skipped: [], columns_found: [], sample: [],
    matched_columns: [{ csv_header: "Device Name", field: "hostname" }], ignored_columns: ["Serial Number"], missing_recommended: ["ip"],
    clients_detected: [{ name: "Acme", count: 2 }], rows: [{ name: "PC-1", client: "Acme", os: "Windows 11" }], rows_total: 12 };
  if (path === "/v1/migrate/ninja/import") return { devices_added: 2, customers_added: 1, skipped: [], next: "Install the agent." };
  return {};
});

describe("Import and Microsoft 365 page", () => {
  it("previews a CSV before importing and then imports it", async () => {
    const calls = [];
    render(<MigratePage api={api(calls)} canWrite devices={[]} />);
    const file = new File(["System Name,Organization\nPC-1,Acme\nPC-2,Acme\n"], "devices.csv", { type: "text/csv" });
    fireEvent.change(screen.getByLabelText("CSV file"), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByText("Check the file")).not.toBeDisabled());
    expect(screen.queryByText(/^Import \d+ devices/)).toBeNull(); // nothing can be imported before it is checked
    fireEvent.click(screen.getByText("Check the file"));
    await waitFor(() => expect(screen.getByText("Import 2 devices")).toBeInTheDocument());
    expect(screen.getByText("Matched columns: Device Name → device name")).toBeInTheDocument();
    expect(screen.getByText("Ignored columns: Serial Number")).toBeInTheDocument();
    expect(screen.getByText(/No IP address found/)).toBeInTheDocument();
    expect(screen.getByText("…and 11 more")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Import 2 devices"));
    await waitFor(() => expect(screen.getByText(/Imported 2 devices and 1 new client/)).toBeInTheDocument());
    expect(calls.filter(([p]) => p.startsWith("/v1/migrate")).map(([p]) => p)).toEqual(["/v1/migrate/ninja/preview", "/v1/migrate/ninja/import"]);
  });

  it("hides the connect form from people who cannot write", async () => {
    render(<MigratePage api={api([])} canWrite={false} devices={[]} />);
    await waitFor(() => expect(screen.getByText("No Microsoft 365 tenants connected")).toBeInTheDocument());
    expect(screen.queryByText("Connect a tenant")).toBeNull();
  });

  it("explains the permission setup and never echoes the secret field value as text", async () => {
    render(<MigratePage api={api([])} canWrite devices={[{ id: 3, hostname: "collector-01", agent_version: "2.7.2", device_type: "server" }]} />);
    await waitFor(() => fireEvent.click(screen.getByText("Connect a tenant")));
    expect(screen.getByText("Create an app registration.")).toBeInTheDocument();
    expect(screen.getByLabelText(/Client secret/)).toHaveAttribute("type", "password");
    expect(screen.getByText("collector-01")).toBeInTheDocument();
  });
});
