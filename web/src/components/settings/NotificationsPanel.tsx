import { useEffect, useMemo, useRef, useState } from "react";

import { trustedServiceWorkerUrl } from "../../lib/trustedTypes";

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
import { dayMonthLabel, removeDeviceCopy } from "../../lib/labels";
import {
  readCachedDeviceId,
  resolvePushIdentity,
  writeCachedDeviceId,
} from "../../lib/pushIdentity";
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
  const [checking, setChecking] = useState(false);
  const [thisDeviceId, setThisDeviceId] = useState<string | null>(() => {
    if (fixture || forced === "granted") {
      return FIXTURE_DEVICES[0]?.id ?? null;
    }
    return readCachedDeviceId();
  });
  const [devicesLoaded, setDevicesLoaded] = useState(false);
  const [identity, setIdentity] = useState<"matched" | "missing" | "unknown">(
    "unknown",
  );
  const [needsReenable, setNeedsReenable] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const thisDevice = devices.find((item) => item.id === thisDeviceId);

  useEffect(() => {
    if (forced !== null || fixture) {
      return;
    }
    if (!narrow) {
      const frame = window.setTimeout(() => {
        setLiveView("desktop");
        void getPushSubscriptions()
          .then((listed) => {
            setDevices(listed);
            setDevicesLoaded(true);
          })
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
          .then((listed) => {
            setDevices(listed);
            setDevicesLoaded(true);
          })
          .catch(() => setDevices([]));
        return;
      }
      setLiveView(permission === "denied" ? "denied" : "ask");
    }, 0);
    return () => window.clearTimeout(frame);
  }, [fixture, forced, narrow]);

  useEffect(() => {
    if (fixture || forced !== null || view !== "granted" || !devicesLoaded) {
      return;
    }
    let cancelled = false;
    void resolvePushIdentity(devices).then((result) => {
      if (cancelled) {
        return;
      }
      setIdentity(result.state);
      if (result.state === "matched") {
        setThisDeviceId(result.deviceId);
        writeCachedDeviceId(result.deviceId);
      } else if (result.state === "missing") {
        setThisDeviceId(null);
        writeCachedDeviceId(null);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [devices, devicesLoaded, fixture, forced, view]);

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
      const registration = await navigator.serviceWorker.register(
        trustedServiceWorkerUrl(),
      );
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
      setThisDeviceId(device.id);
      writeCachedDeviceId(device.id);
      setNeedsReenable(false);
      setTestResult(null);
      setDevicesLoaded(true);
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

  async function refetchDevices() {
    if (fixture || forced !== null) {
      return devices;
    }
    try {
      const listed = await getPushSubscriptions();
      setDevices(listed);
      return listed;
    } catch {
      return devices;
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
      await refetchDevices();
    } catch (error) {
      const code = error instanceof ApiError ? error.code : null;
      if (code === "subscription_gone" || code === "subscription_disabled") {
        setNeedsReenable(true);
        setTestResult("This device needs re-enabling");
      } else {
        setTestResult(
          error instanceof ApiError
            ? error.message
            : "Couldn't send a test notification. Try again.",
        );
      }
      await refetchDevices();
    } finally {
      setTesting(false);
    }
  }

  async function sendTestToAll() {
    setTesting(true);
    setTestResult("Sending…");
    const targets = devices.filter((item) => !item.disabled_at);
    if (fixture || forced !== null) {
      setTestResult(`Test sent to ${targets.length} devices · just now`);
      setTesting(false);
      return;
    }
    const results = await Promise.allSettled(
      targets.map((item) => testPushSubscription(item.id)),
    );
    const failed = results.filter((item) => item.status === "rejected").length;
    if (failed === 0) {
      setTestResult(`Test sent to ${targets.length} devices · just now`);
    } else {
      setTestResult(`failed on ${failed}: Remove it`);
    }
    await refetchDevices();
    setTesting(false);
  }

  function askRemove(device: PushDevice) {
    setRemovingId(device.id);
  }

  function keepDevice() {
    setRemovingId(null);
  }

  async function removeDevice(device: PushDevice) {
    setRemovingId(null);
    const previous = devices;
    setDevices((current) => current.filter((item) => item.id !== device.id));
    if (thisDeviceId === device.id) {
      setThisDeviceId(null);
      writeCachedDeviceId(null);
    }
    if (fixture || forced !== null) {
      onNotice(`${device.name} removed`);
      return;
    }
    try {
      await deletePushSubscription(device.id);
      if (device.id === thisDeviceId) {
        const registration = await navigator.serviceWorker.getRegistration();
        const subscription = await registration?.pushManager.getSubscription();
        await subscription?.unsubscribe();
      }
      onNotice(`${device.name} removed`);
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
          <>
            <Button
              variant="outline"
              disabled={testing || devices.every((item) => item.disabled_at)}
              onClick={() => {
                void sendTestToAll();
              }}
            >
              {testing ? "Sending…" : "Send test to all devices"}
            </Button>
            {testResult !== null ? <p role="status">{testResult}</p> : null}
            <DeviceList
              devices={devices}
              thisDeviceId={null}
              removingId={removingId}
              onAsk={askRemove}
              onKeep={keepDevice}
              onRemove={(device) => {
                void removeDevice(device);
              }}
            />
          </>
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
          disabled={checking}
          onClick={() => {
            if (forced !== null) {
              return;
            }
            setChecking(true);
            window.setTimeout(() => {
              const permission = Notification.permission;
              if (permission === "granted") {
                setLiveView("granted");
              }
              setChecking(false);
            }, 0);
          }}
        >
          {checking ? "Checking…" : "Check again"}
        </Button>
      </div>
    );
  }

  if (view === "ask" || view === "waiting") {
    return (
      <div className="accounts-notify">
        <Button
          variant="primary"
          data-notify-cta
          disabled={waiting}
          onClick={() => {
            void enableNotifications();
          }}
        >
          {waiting
            ? "Waiting for iOS…"
            : "Turn on notifications on this iPhone"}
        </Button>
        <p className="muted">
          Reminders arrive at 9:00 AM Singapore time on this iPhone, once you
          allow notifications.
        </p>
      </div>
    );
  }

  const notSubscribed = identity === "missing" && !needsReenable;
  const broken = needsReenable || Boolean(thisDevice?.disabled_at);
  return (
    <div className="accounts-notify" data-notify-fallback tabIndex={-1}>
      <div
        className={`accounts-notify-banner ${broken || notSubscribed ? "is-warning" : "is-success"}`}
      >
        {notSubscribed
          ? "This iPhone isn't subscribed. Turn notifications on to get reminders."
          : broken
            ? "This device needs re-enabling before reminders will arrive."
            : "Notifications are on for this iPhone · Reminders arrive at 9:00 AM Singapore time"}
      </div>
      {broken || notSubscribed ? (
        <Button
          variant="primary"
          data-notify-cta
          disabled={waiting}
          onClick={() => {
            void enableNotifications();
          }}
        >
          {notSubscribed ? "Turn on notifications on this iPhone" : "Re-enable"}
        </Button>
      ) : (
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
      )}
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
        removingId={removingId}
        onAsk={askRemove}
        onKeep={keepDevice}
        onRemove={(device) => {
          void removeDevice(device);
        }}
      />
    </div>
  );
}

type PendingFocus =
  { kind: "row"; id: string } | { kind: "index"; index: number };

function DeviceList({
  devices,
  thisDeviceId,
  removingId,
  onAsk,
  onKeep,
  onRemove,
}: {
  devices: PushDevice[];
  thisDeviceId: string | null;
  removingId: string | null;
  onAsk: (device: PushDevice) => void;
  onKeep: () => void;
  onRemove: (device: PushDevice) => void;
}) {
  const listRef = useRef<HTMLUListElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const pendingFocus = useRef<PendingFocus | null>(null);

  function keep(id: string) {
    pendingFocus.current = { kind: "row", id };
    onKeep();
  }

  function remove(device: PushDevice, index: number) {
    pendingFocus.current = { kind: "index", index };
    onRemove(device);
  }

  useEffect(() => {
    if (removingId !== null) {
      keepRef.current?.focus();
      return;
    }
    const target = pendingFocus.current;
    if (target === null) {
      return;
    }
    pendingFocus.current = null;
    const buttons = Array.from(
      listRef.current?.querySelectorAll<HTMLButtonElement>(
        "[data-remove-for]",
      ) ?? [],
    );
    const next =
      target.kind === "row"
        ? buttons.find((item) => item.dataset.removeFor === target.id)
        : buttons[Math.min(target.index, buttons.length - 1)];
    if (next !== undefined) {
      next.focus();
      return;
    }
    document
      .querySelector<HTMLElement>("[data-notify-cta], [data-notify-fallback]")
      ?.focus();
  }, [devices, removingId]);

  useEffect(() => {
    if (removingId === null) {
      return;
    }
    function onPointerDown(event: PointerEvent) {
      const row = listRef.current?.querySelector(".device-confirm");
      if (
        row !== null &&
        row !== undefined &&
        !row.contains(event.target as Node)
      ) {
        pendingFocus.current = { kind: "row", id: removingId as string };
        onKeep();
      }
    }
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [onKeep, removingId]);

  return (
    <div>
      <h3>Devices</h3>
      <ul className="device-list" ref={listRef}>
        {devices.map((device, index) =>
          removingId === device.id ? (
            <li
              key={device.id}
              className="device-confirm"
              role="group"
              aria-label={`Remove ${device.name}`}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.stopPropagation();
                  event.preventDefault();
                  keep(device.id);
                }
              }}
            >
              <p>{removeDeviceCopy(device, device.id === thisDeviceId)}</p>
              <div className="device-confirm-actions">
                <Button
                  variant="ghost"
                  ref={keepRef}
                  onClick={() => keep(device.id)}
                >
                  Keep
                </Button>
                <Button variant="danger" onClick={() => remove(device, index)}>
                  Remove
                </Button>
              </div>
            </li>
          ) : (
            <li key={device.id}>
              <div>
                <strong>
                  {device.id === thisDeviceId ? "This iPhone" : device.name}
                </strong>
                <p className="muted">
                  Added {dayMonthLabel(device.created_at.slice(0, 10))}
                  {device.last_success_at !== null
                    ? ` · Last push ${dayMonthLabel(device.last_success_at.slice(0, 10))}`
                    : ""}
                  {device.disabled_at ? " · This device needs re-enabling" : ""}
                </p>
              </div>
              <Button
                variant="ghost"
                data-remove-for={device.id}
                aria-label={`Remove ${device.id === thisDeviceId ? "This iPhone" : device.name}, added ${dayMonthLabel(device.created_at.slice(0, 10))}`}
                onClick={() => onAsk(device)}
              >
                Remove
              </Button>
            </li>
          ),
        )}
      </ul>
    </div>
  );
}
