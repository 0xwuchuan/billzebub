import { useEffect, useMemo, useRef, useState } from "react";

import { signOutBill } from "../api";

type SwitcherEntry = {
  id: string;
  name: string;
  host: string;
  url: string;
  current?: boolean;
};

const APPS: readonly SwitcherEntry[] = [
  {
    id: "bill",
    name: "Bill",
    host: "bill.wuchuan.xyz",
    url: "/",
    current: true,
  },
  {
    id: "pack",
    name: "Pack",
    host: "pack.wuchuan.xyz",
    url: "https://pack.wuchuan.xyz/",
  },
  {
    id: "restock",
    name: "Restock",
    host: "restock.wuchuan.xyz",
    url: "https://restock.wuchuan.xyz/",
  },
];

export function AppSwitcher({
  appsShellUrl = "https://apps.wuchuan.xyz",
}: {
  appsShellUrl?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && window.innerWidth <= 640,
  );
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const filterRef = useRef<HTMLInputElement | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return APPS;
    return APPS.filter(
      (app) =>
        app.name.toLowerCase().includes(q) ||
        app.host.toLowerCase().includes(q),
    );
  }, [query]);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 640px)");
    const onChange = () => setNarrow(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!open) return;
    if (!narrow) {
      filterRef.current?.focus();
    }
    const onPointerDown = (event: PointerEvent) => {
      if (
        !narrow &&
        wrapRef.current !== null &&
        !wrapRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, narrow]);

  // Global G then S chord to toggle the switcher (paused while typing).
  useEffect(() => {
    let armedAt = 0;
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          target.closest("input, textarea, select") !== null)
      ) {
        armedAt = 0;
        return;
      }
      const key = event.key.toLowerCase();
      const now = performance.now();
      if (armedAt > 0 && now - armedAt <= 800 && key === "s") {
        event.preventDefault();
        armedAt = 0;
        setOpen((prev) => !prev);
        return;
      }
      armedAt = key === "g" && !event.repeat ? now : 0;
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function handleSignOut() {
    try {
      await signOutBill();
    } finally {
      window.location.assign("/signin");
    }
  }

  const accountUrl = appsShellUrl.replace(/\/+$/, "") + "/account";

  return (
    <div className="switcher-wrap" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className="switcher-trigger"
        aria-label="Switch app, current: Bill"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => {
          setQuery("");
          setActiveIndex(0);
          setOpen((prev) => !prev);
        }}
      >
        <span className="mark">
          <img src="/icon-192.png" alt="" />
        </span>
        <strong>Billzebub</strong>
        <span className="switcher-chev" aria-hidden="true">
          ▾
        </span>
      </button>

      {open && !narrow ? (
        <div className="switcher-popover" role="dialog" aria-label="Switch app">
          <input
            ref={filterRef}
            type="text"
            role="combobox"
            aria-label="Switch app"
            aria-expanded="true"
            aria-controls="bill-switcher-apps"
            className="switcher-filter"
            placeholder="Switch app…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex((i) =>
                  filtered.length ? (i + 1) % filtered.length : 0,
                );
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex((i) =>
                  filtered.length
                    ? (i - 1 + filtered.length) % filtered.length
                    : 0,
                );
              } else if (e.key === "Enter" && filtered[activeIndex]) {
                e.preventDefault();
                const picked = filtered[activeIndex];
                setOpen(false);
                if (!picked.current) window.location.assign(picked.url);
              }
            }}
          />
          <div
            id="bill-switcher-apps"
            role="listbox"
            aria-label="Apps"
            className="switcher-list"
          >
            {filtered.map((app, index) => (
              <a
                key={app.id}
                role="option"
                aria-selected={index === activeIndex}
                href={app.url}
                className={
                  "switcher-item" + (index === activeIndex ? " active" : "")
                }
                onClick={(e) => {
                  if (app.current) {
                    e.preventDefault();
                    setOpen(false);
                  }
                }}
              >
                <span>
                  {app.name}
                  <span className="switcher-item-host">{app.host}</span>
                </span>
                {app.current ? (
                  <span className="switcher-check" aria-hidden="true">
                    ✓
                  </span>
                ) : null}
              </a>
            ))}
          </div>
          <div className="switcher-sep" />
          <a className="switcher-item" href={accountUrl}>
            <span>Account &amp; security</span>
          </a>
          <button
            type="button"
            className="switcher-item"
            onClick={() => {
              void handleSignOut();
            }}
          >
            <span>Sign out</span>
          </button>
        </div>
      ) : null}

      {open && narrow ? (
        <>
          <button
            type="button"
            className="switcher-backdrop"
            aria-label="Close app switcher"
            onClick={() => setOpen(false)}
          />
          <div className="switcher-sheet" role="dialog" aria-label="Switch app">
            <div className="switcher-sheet-head">
              <h2>Switch app</h2>
              <button
                type="button"
                className="auth-link-btn"
                onClick={() => setOpen(false)}
              >
                Close
              </button>
            </div>
            <div className="switcher-list">
              {APPS.map((app) => (
                <a
                  key={app.id}
                  href={app.url}
                  className="switcher-item"
                  onClick={(e) => {
                    if (app.current) {
                      e.preventDefault();
                      setOpen(false);
                    }
                  }}
                >
                  <span>
                    {app.name}
                    <span className="switcher-item-host">{app.host}</span>
                  </span>
                  {app.current ? (
                    <span className="switcher-check" aria-hidden="true">
                      ✓
                    </span>
                  ) : null}
                </a>
              ))}
            </div>
            <div className="switcher-sep" />
            <a className="switcher-item" href={accountUrl}>
              <span>Account &amp; security</span>
            </a>
            <button
              type="button"
              className="switcher-item"
              onClick={() => {
                void handleSignOut();
              }}
            >
              <span>Sign out</span>
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
