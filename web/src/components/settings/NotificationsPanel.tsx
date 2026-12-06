import { useEffect, useMemo, useState } from "react";

import {
  ApiError,
  createPushSubscription,
  deletePushSubscription,
  getPushSubscriptions,
  getVapidPublicKey,
  testPushSubscription,
  type PushDevice,
} from "../../api";
import {
  FIXTURE_DEVICES,
  readNotifyShot,
  type NotifyShot,
} from "../../dev/cardDueFixture";
import { dayMonthLabel } from "../../lib/labels";
import { Button } from "../ui/Button";

export type NotifyView =
  "desktop" | "not-installed" | "ask" | "waiting" | "granted" | "denied";

function hasPushManager(): boolean {
  return typeof window !== "undefined" && "PushManager" in window;
}

function isStandalone(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const media = window.matchMedia("(display-mode: standalone)").matches;
  const legacy =
    "standalone" in window.navigator &&
    Boolean((window.navigator as { standalone?: boolean }).standalone);
  return media || legacy;
}

function urlBase64ToUint8Array(value: string): Uint8Array {
  const padding = "=".repeat((4 - (value.length % 4)) % 4);
  const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const output = new Uint8Array(raw.length);
  for (let index = 0; index < raw.length; index += 1) {
    output[index] = raw.charCodeAt(index);
  }
  return output;
}

export function NotificationsPanel({
  fixture = false,
  shot = null,
  narrow,
  onNotice,
}: {
  fixture?: boolean;
  shot?: NotifyShot | null;
  narrow: boolean;
  onNotice: (message: string, undo?: () => void) => void;
}) {
  const forced = shot ?? (import.meta.env.DEV ? readNotifyShot() : null);
  const desktop = forced === "desktop" || (!forced && !narrow);
  const [liveView, setLiveView] = useState<NotifyView>(
    desktop ? "desktop" : "ask",
  );
  const view: NotifyView =
    forced === "desktop" ? "desktop" : forced !== null ? forced : liveView;
  const [devices, setDevices] = useState<PushDevice[]>(
    fixture || forced === "granted" ? FIXTURE_DEVICES : [],
  );
  const [testResult, setTestResult] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const thisDeviceId = devices[0]?.id ?? null;

  useEffect(() => {
    if (forced !== null || fixture) {
      return;
    }
    if (!narrow) {
      const frame = window.setTimeout(() => {
        setLiveView("desktop");
        void getPushSubscriptions()
          .then(setDevices)
          .catch(() => setDevices([]));
      }, 0);
      return () => window.clearTimeout(frame);
    }
    const frame = window.setTimeout(() => {
      if (!hasPushManager() || !isStandalone()) {
        setLiveView("not-installed");
        return;
      }
      const permission = Notification.permission;
      if (permission === "granted") {
        setLiveView("granted");
        void getPushSubscriptions()
          .then(setDevices)
          .catch(() => setDevices([]));
        return;
      }
      setLiveView(permission === "denied" ? "denied" : "ask");
    }, 0);
    return () => window.clearTimeout(frame);
  }, [fixture, forced, narrow]);

  async function enableNotifications() {
    setWaiting(true);
    setLiveView("waiting");
    try {
      const vapid = await getVapidPublicKey();
      if (!vapid.enabled || vapid.public_key === null) {
        setTestResult("Push is not configured on the server.");
        setLiveView("ask");
        return;
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setLiveView(permission === "denied" ? "denied" : "ask");
        return;
      }
      const registration = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(
          vapid.public_key,
        ) as BufferSource,
      });
      const json = subscription.toJSON();
      if (
        json.endpoint === undefined ||
        json.keys?.p256dh === undefined ||
        json.keys.auth === undefined
      ) {
        throw new Error("incomplete subscription");
      }
      const device = await createPushSubscription({
        endpoint: json.endpoint,
        keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
        user_agent: navigator.userAgent,
      });
      setDevices((current) => [
        device,
        ...current.filter((item) => item.id !== device.id),
      ]);
      setLiveView("granted");
    } catch (error) {
      setTestResult(
        error instanceof Error
          ? error.message
          : "Couldn't enable notifications.",
      );
      setLiveView("ask");
    } finally {
      setWaiting(false);
    }
  }

  async function sendTest(id: string) {
    setTesting(true);
    setTestResult("Sending…");
    try {
      if (fixture || forced !== null) {
        setTestResult("Sent just now — look for it on your lock screen");
        return;
      }
      await testPushSubscription(id);
      setTestResult("Sent just now — look for it on your lock screen");
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.message
          : "Couldn't send a test notification. Try again.";
      setTestResult(message);
    } finally {
      setTesting(false);
    }
  }

  async function removeDevice(device: PushDevice) {
    const previous = devices;
    setDevices((current) => current.filter((item) => item.id !== device.id));
    onNotice(`${device.name} removed`, () => {
      setDevices(previous);
    });
    if (fixture || forced !== null) {
      return;
    }
    try {
      await deletePushSubscription(device.id);
    } catch (error) {
      setDevices(previous);
      onNotice(
        error instanceof Error ? error.message : "Couldn't remove that device.",
      );
    }
  }

  const desktopCopy = useMemo(
    () => (
      <p>
        Notifications are sent to your iPhone. Open billzebub from the Home
        Screen on that iPhone to turn them on. Desktop can't subscribe.
      </p>
    ),
    [],
  );

  if (view === "desktop") {
    return (
      <div className="accounts-notify">
        {desktopCopy}
        {devices.length > 0 ? (
          <DeviceList
            devices={devices}
            thisDeviceId={null}
            onRemove={removeDevice}
          />
        ) : (
          <p className="muted">No iPhone is subscribed yet.</p>
        )}
      </div>
    );
  }

  if (view === "not-installed") {
    return (
      <div className="accounts-notify">
        <ol className="notify-steps">
          <li>
            <span aria-hidden="true">1</span>
            <span>Tap Share</span>
          </li>
          <li>
            <span aria-hidden="true">2</span>
            <span>Add to Home Screen</span>
          </li>
          <li>
            <span aria-hidden="true">3</span>
            <span>Open billzebub from the Home Screen</span>
          </li>
        </ol>
        <Button variant="primary" disabled>
          Turn on notifications on this iPhone
        </Button>
        <p className="muted">
          Needs iOS 16.4 or later. Open the app from the Home Screen to enable
          push.
        </p>
      </div>
    );
  }

  if (view === "denied") {
    return (
      <div className="accounts-notify">
        <div className="accounts-notify-banner is-warning">
          Notifications are off for this iPhone. On the iPhone, go to Settings ›
          Notifications › billzebub › Allow Notifications.
        </div>
        <Button
          variant="outline"
          onClick={() => {
            if (forced !== null) {
              return;
            }
            const permission = Notification.permission;
            if (permission === "granted") {
              setLiveView("granted");
            }
          }}
        >
          Check again
        </Button>
      </div>
    );
  }

  if (view === "ask" || view === "waiting") {
    return (
      <div className="accounts-notify">
        <Button
          variant="primary"
          disabled={waiting}
          onClick={() => {
            void enableNotifications();
          }}
        >
          {waiting
            ? "Waiting for iOS…"
            : "Turn on notifications on this iPhone"}
        </Button>
      </div>
    );
  }

  return (
    <div className="accounts-notify">
      <div className="accounts-notify-banner is-success">
        Notifications are on for this iPhone · Reminders arrive at 9:00 AM
        Singapore time
      </div>
      <Button
        variant="outline"
        disabled={testing || thisDeviceId === null}
        onClick={() => {
          if (thisDeviceId !== null) {
            void sendTest(thisDeviceId);
          }
        }}
      >
        {testing ? "Sending…" : "Send test notification"}
      </Button>
      {testResult !== null ? (
        <div
          className={`accounts-notify-banner ${testResult.startsWith("Sent") ? "is-success" : "is-danger"}`}
          role="status"
        >
          {testResult}
        </div>
      ) : null}
      <DeviceList
        devices={devices}
        thisDeviceId={thisDeviceId}
        onRemove={removeDevice}
      />
    </div>
  );
}

function DeviceList({
  devices,
  thisDeviceId,
  onRemove,
}: {
  devices: PushDevice[];
  thisDeviceId: string | null;
  onRemove: (device: PushDevice) => void;
}) {
  return (
    <div>
      <h3>Devices</h3>
      <ul className="device-list">
        {devices.map((device) => (
          <li key={device.id}>
            <div>
              <strong>
                {device.name}
                {device.id === thisDeviceId ? " · This device" : ""}
              </strong>
              <p className="muted">
                Added {dayMonthLabel(device.created_at.slice(0, 10))}
                {device.last_success_at !== null
                  ? ` · Last push ${dayMonthLabel(device.last_success_at.slice(0, 10))}`
                  : ""}
                {device.disabled_at ? " · This device needs re-enabling" : ""}
              </p>
            </div>
            <Button variant="ghost" onClick={() => onRemove(device)}>
              Remove
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}
