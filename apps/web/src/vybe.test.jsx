import { describe, expect, it } from "vitest";
import { splitSubnet, subnet } from "./Vybe";

describe("subnet calculator", () => {
  it("works out a /24", () => {
    const s = subnet("192.168.10.77/24");
    expect(s).toMatchObject({ network: "192.168.10.0", broadcast: "192.168.10.255", mask: "255.255.255.0", wildcard: "0.0.0.255",
      first: "192.168.10.1", last: "192.168.10.254", hosts: 254, private: true });
  });
  it("handles /22, /31 and /32, and public space", () => {
    expect(subnet("10.20.3.9/22")).toMatchObject({ network: "10.20.0.0", broadcast: "10.20.3.255", hosts: 1022 });
    expect(subnet("10.0.0.0/31").hosts).toBe(2);
    expect(subnet("8.8.8.8/32")).toMatchObject({ hosts: 1, private: false, first: "8.8.8.8" });
    expect(subnet("172.31.0.1/16").private).toBe(true);
    expect(subnet("172.32.0.1/16").private).toBe(false);
  });
  it("rejects bad input", () => {
    expect(subnet("300.1.1.1/24")).toBeNull();
    expect(subnet("10.0.0.0/33")).toBeNull();
    expect(subnet("hello")).toBeNull();
  });
  it("splits into smaller subnets", () => {
    expect(splitSubnet("192.168.10.0/24", 26)).toEqual(["192.168.10.0/26", "192.168.10.64/26", "192.168.10.128/26", "192.168.10.192/26"]);
    expect(splitSubnet("192.168.10.0/24", 24)).toEqual([]);
  });
});
