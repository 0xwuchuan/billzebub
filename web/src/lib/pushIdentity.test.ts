import { createHash } from "node:crypto";

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  matchDevice,
  readCachedDeviceId,
  resolvePushIdentity,
  sha256Hex,
  writeCachedDeviceId,
} from "./pushIdentity";

const ENDPOINT = "https://push.example.test/synthetic";

function stubSubscription(endpoint: string | null | "no-registration") {
  const getRegistration = vi.fn(async () =>
    endpoint === "no-registration"
      ? undefined
      : {
          pushManager: {
            getSubscription: async () =>
              endpoint === null ? null : { endpoint },
          },
        },
  );
  vi.stubGlobal("navigator", { serviceWorker: { getRegistration } });
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("push identity", () => {
  it("hashes like the server (sha256 hex)", async () => {
    expect(await sha256Hex("abc")).toBe(
      createHash("sha256").update("abc").digest("hex"),
    );
  });

  it("derives this device from the live subscription endpoint, not storage", async () => {
    const hash = await sha256Hex(ENDPOINT);
    stubSubscription(ENDPOINT);
    localStorage.clear(); // a relaunched PWA has no cache at all
    const devices = [
      { id: "other", endpoint_hash: "0".repeat(64) },
      { id: "mine", endpoint_hash: hash },
    ];
    expect(matchDevice(devices, hash)).toBe("mine");
    expect(await resolvePushIdentity(devices)).toEqual({
      state: "matched",
      deviceId: "mine",
    });
  });

  it("says missing when the browser has no subscription or the server lost it", async () => {
    stubSubscription(null);
    expect(
      await resolvePushIdentity([{ id: "a", endpoint_hash: "x" }]),
    ).toEqual({
      state: "missing",
    });
    stubSubscription(ENDPOINT);
    expect(
      await resolvePushIdentity([{ id: "a", endpoint_hash: "x" }]),
    ).toEqual({
      state: "missing",
    });
    stubSubscription("no-registration");
    expect(await resolvePushIdentity([])).toEqual({ state: "missing" });
  });

  it("caches the id for first paint only", () => {
    writeCachedDeviceId("abc");
    expect(readCachedDeviceId()).toBe("abc");
    writeCachedDeviceId(null);
    expect(readCachedDeviceId()).toBeNull();
  });
});
