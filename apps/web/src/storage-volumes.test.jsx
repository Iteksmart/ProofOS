import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { InventoryDetail } from "./Operations";
import { StoragePage } from "./StorageBackups";

test("endpoint and fleet storage show the server's aggregate without recounting raw mounts", async () => {
  const GiB = 2 ** 30;
  const volume = {
    device_id: 26357, hostname: "htch-runtime", device: "/dev/mapper/rv", volume_key: "rv",
    filesystem: "btrfs", fs_uuid: "34a2a435-d426-489f-9fa7-b5e34241d4d1",
    mountpoints: ["/home/hatch", "/var/lib/hatch/git"],
    total_bytes: 150 * GiB, used_bytes: 2 * GiB, free_bytes: 148 * GiB, used_percent: 1.3,
    status: "ok", monitored: true,
  };
  const smallVolume = {
    ...volume, device: "/dev/mapper/opt_hatch_private", volume_key: "private",
    filesystem: "squashfs", fs_uuid: null, read_only: true, mountpoints: ["/opt/hatch-private/configs"],
    total_bytes: 90 * 2 ** 20, used_bytes: 90 * 2 ** 20, free_bytes: 0, used_percent: 100,
    monitored: false,
  };
  const storage = {
    volumes: [volume, smallVolume],
    totals: {
      total_bytes: volume.total_bytes + smallVolume.total_bytes,
      used_bytes: volume.used_bytes + smallVolume.used_bytes,
      free_bytes: volume.free_bytes, critical: 0, warning: 0, failing_disks: 0,
    },
  };
  const { unmount } = render(<InventoryDetail snapshot={{
    inventory: { disks: Array(8).fill(volume), networks: [], software: [], errors: [] },
    collected_at: new Date().toISOString(), storage,
  }} />);
  const endpointTable = within(screen.getByRole("region", { name: "Storage" }));
  expect(endpointTable.getAllByRole("row")).toHaveLength(3);
  expect(endpointTable.getByText("/home/hatch, /var/lib/hatch/git")).toBeTruthy();
  expect(endpointTable.getByText(/150\.1 GB total/)).toBeTruthy();
  expect(endpointTable.getByText("2.0 GB (1.3%)")).toBeTruthy();
  expect(endpointTable.getByRole("columnheader", { name: "Filesystem UUID" })).toBeTruthy();
  expect(endpointTable.getByText(volume.fs_uuid)).toBeTruthy();
  expect(within(endpointTable.getByRole("row", { name: /opt_hatch_private/ })).getByText("Not reported")).toBeTruthy();
  unmount();

  const other = { ...volume, device_id: 26355, hostname: "muse-vm", mountpoints: ["/muse"] };
  render(<StoragePage api={async () => ({
    volumes: [...storage.volumes, other],
    totals: { ...storage.totals, total_bytes: storage.totals.total_bytes + other.total_bytes,
      used_bytes: storage.totals.used_bytes + other.used_bytes, free_bytes: storage.totals.free_bytes + other.free_bytes },
    endpoint_totals: [
      { device_id: volume.device_id, hostname: volume.hostname, ...storage.totals },
      { device_id: other.device_id, hostname: other.hostname, total_bytes: other.total_bytes,
        used_bytes: other.used_bytes, free_bytes: other.free_bytes },
    ],
    disks: [], thresholds: { warning_percent: 85, critical_percent: 95, forecast_days: 14 },
  })} canWrite={false} />);
  await screen.findByText("300.1 GB", { exact: true });
  expect(screen.getAllByRole("row")).toHaveLength(4);
  fireEvent.change(screen.getByLabelText("Storage endpoint"), { target: { value: "26357" } });
  await screen.findByText("150.1 GB", { exact: true });
  expect(screen.getAllByRole("row")).toHaveLength(3);
  expect(screen.getByText("/home/hatch, /var/lib/hatch/git")).toBeTruthy();
  expect(screen.getByText("/dev/mapper/opt_hatch_private")).toBeTruthy();
  expect(screen.getByRole("columnheader", { name: "Filesystem UUID" })).toBeTruthy();
  expect(screen.getByText(volume.fs_uuid)).toBeTruthy();
  expect(within(screen.getByRole("row", { name: /opt_hatch_private/ })).getByText("Not reported")).toBeTruthy();
  expect(screen.getByText("squashfs · Read-only")).toBeTruthy();
});
