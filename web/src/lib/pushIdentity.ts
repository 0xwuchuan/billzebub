/** Which server-side push device is this browser? Derived from the live push
 * subscription's endpoint (the server returns only its SHA-256, never the URL).
 * localStorage is a cache for the first paint only; it is never the source of truth. */

const CACHE_KEY = "bz-this-push-device";

export type PushIdentity =
  | { state: "matched"; deviceId: string }
  | { state: "missing" }
  | { state: "unknown" };

export function readCachedDeviceId(): string | null {
  try {
    return typeof localStorage === "undefined"
      ? null
      : localStorage.getItem(CACHE_KEY);
  } catch {
    return null;
  }
}

export function writeCachedDeviceId(id: string | null): void {
  try {
    if (typeof localStorage === "undefined") {
      return;
    }
    if (id === null) {
      localStorage.removeItem(CACHE_KEY);
    } else {
      localStorage.setItem(CACHE_KEY, id);
    }
  } catch {
    // Storage can be unavailable (private mode); the cache is optional.
  }
}

export async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

export async function currentEndpoint(): Promise<string | null | undefined> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return undefined;
  }
  const registration = await navigator.serviceWorker.getRegistration();
  if (registration === undefined) {
    return null;
  }
  const subscription = await registration.pushManager.getSubscription();
  return subscription === null ? null : subscription.endpoint;
}

export function matchDevice(
  devices: readonly { id: string; endpoint_hash?: string | null }[],
  endpointHash: string,
): string | null {
  return (
    devices.find((item) => item.endpoint_hash === endpointHash)?.id ?? null
  );
}

export async function resolvePushIdentity(
  devices: readonly { id: string; endpoint_hash?: string | null }[],
): Promise<PushIdentity> {
  try {
    const endpoint = await currentEndpoint();
    if (endpoint === undefined) {
      return { state: "unknown" };
    }
    if (endpoint === null) {
      return { state: "missing" };
    }
    const matched = matchDevice(devices, await sha256Hex(endpoint));
    return matched === null
      ? { state: "missing" }
      : { state: "matched", deviceId: matched };
  } catch {
    return { state: "unknown" };
  }
}
