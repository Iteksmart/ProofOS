import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import UpdateNotice from "./UpdateNotice";

function page(name) {
  const script = document.createElement("script");
  script.src = `/assets/index-${name}.js`;
  script.type = "text/plain";
  document.head.appendChild(script);
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); document.head.innerHTML = ""; });

describe("UpdateNotice", () => {
  it("offers a reload only when the server has a newer build", async () => {
    page("old1");
    vi.stubGlobal("fetch", vi.fn(async () => ({ text: async () => '<script src="/assets/index-new2.js"></script>' })));
    render(<UpdateNotice every={10} />);
    expect(await screen.findByRole("button", { name: "Reload" })).toBeTruthy();
  });

  it("stays quiet when the build is the same", async () => {
    page("same");
    const fetcher = vi.fn(async () => ({ text: async () => '<script src="/assets/index-same.js"></script>' }));
    vi.stubGlobal("fetch", fetcher);
    render(<UpdateNotice every={10} />);
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Reload" })).toBeNull();
  });
});
