import { createHash } from "node:crypto";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type PushDevice } from "../../api";
import { FIXTURE_DEVICES } from "../../dev/cardDueFixture";

const ENDPOINT = "https://push.example.test/synthetic";
const thisDevice: PushDevice = {
  ...FIXTURE_DEVICES[0]!,
  disabled_at: null,
  endpoint_hash: createHash("sha256").update(ENDPOINT).digest("hex"),
};

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof import("../../api")>("../../api");
  return {
    ...actual,
    getVapidPublicKey: vi.fn(),
    createPushSubscription: vi.fn(),
    testPushSubscription: vi.fn(),
    getPushSubscriptions: vi.fn(),
    deletePushSubscription: vi.fn(),
  };
});

import {
  createPushSubscription,
  getPushSubscriptions,
  getVapidPublicKey,
  testPushSubscription,
} from "../../api";
import { NotificationsPanel } from "./NotificationsPanel";

const vapid = getVapidPublicKey as unknown as ReturnType<typeof vi.fn>;
const create = createPushSubscription as unknown as ReturnType<typeof vi.fn>;
const testPush = testPushSubscription as unknown as ReturnType<typeof vi.fn>;
const list = getPushSubscriptions as unknown as ReturnType<typeof vi.fn>;

function stubStandaloneGranted() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: query.includes("standalone"),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }),
  });
  const subscription = {
    endpoint: ENDPOINT,
    toJSON: () => ({
      endpoint: ENDPOINT,
      keys: { p256dh: "synthetic-public", auth: "synthetic-auth" },
    }),
  };
  const registration = {
    pushManager: {
      subscribe: async () => subscription,
      getSubscription: async () => subscription,
    },
  };
  Object.defineProperty(window.navigator, "serviceWorker", {
    configurable: true,
    value: {
      register: async () => registration,
      ready: Promise.resolve(registration),
      getRegistration: async () => registration,
    },
  });
  Object.defineProperty(window, "Notification", {
    configurable: true,
    value: {
      permission: "granted",
      requestPermission: async () => "granted",
    },
  });
  Object.defineProperty(window, "PushManager", {
    configurable: true,
    value: function PushManager() {},
  });
}

describe("NotificationsPanel re-enable", () => {
  beforeEach(() => {
    stubStandaloneGranted();
    localStorage.setItem("bz-this-push-device", thisDevice.id);
    list.mockResolvedValue([thisDevice]);
    vapid.mockResolvedValue({ enabled: true, public_key: "B".repeat(88) });
    create.mockResolvedValue(thisDevice);
    testPush.mockReset();
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("clears the needs-re-enabling warning after a successful Re-enable", async () => {
    testPush.mockRejectedValueOnce(
      new ApiError("This device needs re-enabling", "subscription_gone"),
    );
    render(<NotificationsPanel narrow onNotice={vi.fn()} />);

    const send = await screen.findByRole("button", {
      name: "Send test notification",
    });
    fireEvent.click(send);
    expect(
      await screen.findByText("This device needs re-enabling"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Re-enable" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Re-enable" }));
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Send test notification" }),
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByText("This device needs re-enabling"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/This device needs re-enabling before reminders/),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Notifications are on for this iPhone/),
    ).toBeInTheDocument();
  });
});
