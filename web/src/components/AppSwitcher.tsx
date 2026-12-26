import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { signOutBill, type OwnerIdentity } from "../api";
import { useBackgroundInert } from "../hooks/useBackgroundInert";
import { useDialogFocus } from "../hooks/useDialogFocus";

type SwitcherEntry = {
  id: string;
  name: string;
  host: string;
  url: string;
  chordKey: string;
  current?: boolean;
};

const APPS: readonly SwitcherEntry[] = [
  {
    id: "bill",
    name: "Bill",
    host: "bill.wuchuan.xyz",
    url: "/",
    chordKey: "B",
    current: true,
  },
  {
    id: "pack",
    name: "Pack",
    host: "pack.wuchuan.xyz",
    url: "https://pack.wuchuan.xyz/",
    chordKey: "P",
  },
  {
    id: "restock",
    name: "Restock",
    host: "restock.wuchuan.xyz",
    url: "https://restock.wuchuan.xyz/",
    chordKey: "R",
  },
];

const SWITCHER_INERT_SELECTORS = [
  ".rail",
  ".topbar",
  ".stage",
  ".nav-drawer",
] as const;

// The desktop rail and the phone nav drawer can each mount an AppSwitcher.
// Only the first mounted instance listens for G chords, so one chord fires once.
const chordOwners = new Set<symbol>();

function defaultNavigate(url: string) {
  window.location.assign(url);
}

function identityInitial(identity: OwnerIdentity): string {
  const source = (identity.name || identity.login || "?").trim();
  return (source[0] ?? "?").toUpperCase();
}

export function AppSwitcher({
  appsShellUrl = "https://apps.wuchuan.xyz",
  identity = null,
  onNavigate = defaultNavigate,
}: {
  appsShellUrl?: string;
  identity?: OwnerIdentity | null;
  onNavigate?: (url: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && window.innerWidth <= 640,
  );
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const filterRef = useRef<HTMLInputElement | null>(null);
  const [popoverPos, setPopoverPos] = useState<{ top: number; left: number }>({
    top: 52,
    left: 12,
  });

  const accountUrl = appsShellUrl.replace(/\/+$/, "") + "/account";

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

  useBackgroundInert(open && narrow, SWITCHER_INERT_SELECTORS);

  useEffect(() => {
    if (!open) return;
    let pointerDownInsidePopover = false;
    const updatePosition = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (rect) {
        setPopoverPos({ top: rect.bottom + 6, left: rect.left });
      }
    };
    if (!narrow) {
      updatePosition();
      filterRef.current?.focus();
    }
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      pointerDownInsidePopover =
        popoverRef.current !== null && popoverRef.current.contains(target);
      if (
        !narrow &&
        wrapRef.current !== null &&
        !wrapRef.current.contains(target) &&
        !(popoverRef.current !== null && popoverRef.current.contains(target))
      ) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        if (!narrow) {
          triggerRef.current?.focus();
        }
      }
    };
    const onPointerUp = () => {
      // Let a focusout timeout scheduled by this press observe the flag first.
      window.setTimeout(() => {
        pointerDownInsidePopover = false;
      }, 0);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", updatePosition);
    // Capture so scrolls inside nested containers also reposition the popover.
    window.addEventListener("scroll", updatePosition, true);
    const onFocusOut = (event: FocusEvent) => {
      if (narrow) return;
      const next = event.relatedTarget;
      const popover = popoverRef.current;
      if (popover === null) return;
      if (next instanceof Node) {
        if (!popover.contains(next)) setOpen(false);
        return;
      }
      // relatedTarget is null when focus moves to <body> (Tab past the last
      // item) or when a non-focusable area is pressed. Decide after the
      // pointer sequence settles.
      window.setTimeout(() => {
        const active = document.activeElement;
        if (popoverRef.current !== popover || !popover.isConnected) return;
        if (active instanceof Node && popover.contains(active)) return;
        if (pointerDownInsidePopover) return;
        setOpen(false);
      }, 0);
    };
    const popoverNode = popoverRef.current;
    popoverNode?.addEventListener("focusout", onFocusOut);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
      popoverNode?.removeEventListener("focusout", onFocusOut);
    };
  }, [open, narrow]);

  // Global G chords: G S toggles switcher; G B/P/R/A jump to Bill/Pack/Restock/Account.
  useEffect(() => {
    const owner = Symbol("switcher-chords");
    const isOwner = chordOwners.size === 0;
    chordOwners.add(owner);
    if (!isOwner) {
      return () => {
        chordOwners.delete(owner);
      };
    }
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
      if (armedAt > 0 && now - armedAt <= 800) {
        if (key === "s") {
          event.preventDefault();
          armedAt = 0;
          setQuery("");
          setActiveIndex(0);
          setOpen((prev) => !prev);
          return;
        }
        if (key === "b") {
          event.preventDefault();
          armedAt = 0;
          setOpen(false);
          onNavigate("/");
          return;
        }
        if (key === "p") {
          event.preventDefault();
          armedAt = 0;
          setOpen(false);
          onNavigate("https://pack.wuchuan.xyz/");
          return;
        }
        if (key === "r") {
          event.preventDefault();
          armedAt = 0;
          setOpen(false);
          onNavigate("https://restock.wuchuan.xyz/");
          return;
        }
        if (key === "a") {
          event.preventDefault();
          armedAt = 0;
          setOpen(false);
          onNavigate(accountUrl);
          return;
        }
      }
      armedAt = key === "g" && !event.repeat ? now : 0;
    };
    window.addEventListener("keydown", onKey);
    return () => {
      chordOwners.delete(owner);
      window.removeEventListener("keydown", onKey);
    };
  }, [accountUrl, onNavigate]);

  async function handleSignOut() {
    try {
      await signOutBill();
    } finally {
      onNavigate("/signin");
    }
  }

  const activeEntry = filtered[activeIndex];
  const activeDescendantId = activeEntry
    ? `bill-switcher-opt-${activeEntry.id}`
    : undefined;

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

      {open && !narrow
        ? createPortal(
            <div
              ref={popoverRef}
              className="switcher-popover"
              role="dialog"
              aria-label="Switch app"
              style={{ top: popoverPos.top, left: popoverPos.left }}
            >
              <div className="switcher-filter-row">
                <input
                  ref={filterRef}
                  type="text"
                  role="combobox"
                  aria-label="Switch app"
                  aria-expanded="true"
                  aria-controls="bill-switcher-apps"
                  aria-activedescendant={activeDescendantId}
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
                      if (!picked.current) onNavigate(picked.url);
                    }
                  }}
                />
                <kbd className="switcher-kbd" aria-hidden="true">
                  esc
                </kbd>
              </div>
              <p className="switcher-section">Apps</p>
              <div
                id="bill-switcher-apps"
                role="listbox"
                aria-label="Apps"
                className="switcher-list"
              >
                {filtered.map((app, index) => (
                  <a
                    key={app.id}
                    id={`bill-switcher-opt-${app.id}`}
                    role="option"
                    aria-selected={index === activeIndex}
                    href={app.url}
                    className={
                      "switcher-item switcher-app-item" +
                      (app.current ? " is-current" : "") +
                      (index === activeIndex ? " active" : "")
                    }
                    onClick={(e) => {
                      if (app.current) {
                        e.preventDefault();
                        setOpen(false);
                      }
                    }}
                  >
                    <span className="switcher-item-main">
                      <span
                        className={
                          "switcher-app-tile" +
                          (app.current ? " is-current" : "")
                        }
                        aria-hidden="true"
                      >
                        {app.name[0]}
                      </span>
                      <span className="switcher-item-text">
                        <span className="switcher-item-name">{app.name}</span>
                        <span className="switcher-item-host">{app.host}</span>
                      </span>
                    </span>
                    <span className="switcher-item-right">
                      {app.current ? (
                        <span className="switcher-check" aria-hidden="true">
                          ✓
                        </span>
                      ) : null}
                      <span className="switcher-chord" aria-hidden="true">
                        <kbd className="switcher-kbd">G</kbd>
                        <kbd className="switcher-kbd">{app.chordKey}</kbd>
                      </span>
                    </span>
                  </a>
                ))}
              </div>
              <div className="switcher-sep" />
              {identity !== null ? (
                <div
                  className="switcher-identity"
                  data-testid="switcher-identity"
                >
                  <span className="switcher-avatar" aria-hidden="true">
                    {identityInitial(identity)}
                  </span>
                  <span className="switcher-identity-text">
                    <strong className="switcher-identity-name">
                      {identity.name}
                    </strong>
                    <span className="switcher-identity-login">
                      {identity.login}
                    </span>
                  </span>
                </div>
              ) : null}
              <a className="switcher-item" href={accountUrl}>
                <span>Account &amp; security</span>
                <span className="switcher-chord" aria-hidden="true">
                  <kbd className="switcher-kbd">G</kbd>
                  <kbd className="switcher-kbd">A</kbd>
                </span>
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
              <div className="switcher-sep" />
              <div className="switcher-footer" aria-hidden="true">
                <span>
                  <kbd className="switcher-kbd">↑</kbd>
                  <kbd className="switcher-kbd">↓</kbd> move
                </span>
                <span>
                  <kbd className="switcher-kbd">↵</kbd> open
                </span>
                <span>
                  <kbd className="switcher-kbd">G</kbd>
                  <kbd className="switcher-kbd">S</kbd> toggle
                </span>
              </div>
            </div>,
            document.body,
          )
        : null}

      {open && narrow
        ? createPortal(
            <SwitcherMobileSheet
              accountUrl={accountUrl}
              identity={identity}
              onClose={() => setOpen(false)}
              onSignOut={() => {
                void handleSignOut();
              }}
            />,
            document.body,
          )
        : null}
    </div>
  );
}

function SwitcherMobileSheet({
  accountUrl,
  identity,
  onClose,
  onSignOut,
}: {
  accountUrl: string;
  identity: OwnerIdentity | null;
  onClose: () => void;
  onSignOut: () => void;
}) {
  const sheetRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus(sheetRef);

  return (
    <>
      <button
        type="button"
        className="switcher-backdrop"
        aria-label="Close app switcher"
        onClick={onClose}
      />
      <div
        ref={sheetRef}
        className="switcher-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="Switch app"
        tabIndex={-1}
      >
        <div className="switcher-sheet-grabber" aria-hidden="true" />
        <div className="switcher-sheet-head">
          <h2>Switch app</h2>
          <button
            type="button"
            className="auth-link-btn switcher-sheet-close"
            onClick={onClose}
          >
            Close
          </button>
        </div>
        <div className="switcher-list">
          {APPS.map((app) => (
            <a
              key={app.id}
              href={app.url}
              className={
                "switcher-item switcher-sheet-row" +
                (app.current ? " is-current" : "")
              }
              onClick={(e) => {
                if (app.current) {
                  e.preventDefault();
                  onClose();
                }
              }}
            >
              <span className="switcher-item-main">
                <span
                  className={
                    "switcher-app-tile" + (app.current ? " is-current" : "")
                  }
                  aria-hidden="true"
                >
                  {app.name[0]}
                </span>
                <span className="switcher-item-text">
                  <span className="switcher-item-name">{app.name}</span>
                  <span className="switcher-item-host">
                    {app.current ? `${app.host} · this app` : app.host}
                  </span>
                </span>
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
        {identity !== null ? (
          <div className="switcher-identity" data-testid="switcher-identity">
            <span className="switcher-avatar" aria-hidden="true">
              {identityInitial(identity)}
            </span>
            <span className="switcher-identity-text">
              <strong className="switcher-identity-name">
                {identity.name}
              </strong>
              <span className="switcher-identity-login">{identity.login}</span>
            </span>
          </div>
        ) : null}
        <a className="switcher-item switcher-sheet-action" href={accountUrl}>
          <span>Account &amp; security</span>
        </a>
        <button
          type="button"
          className="switcher-item switcher-sheet-action"
          onClick={onSignOut}
        >
          <span>Sign out</span>
        </button>
      </div>
    </>
  );
}
