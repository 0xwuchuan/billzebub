import { useEffect, useRef, type RefObject } from "react";

import { recentlyActivated } from "../lib/lastActivated";

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function focusables(dialog: HTMLElement): HTMLElement[] {
  return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => element.closest("[hidden],[inert]") === null,
  );
}

/**
 * Modal focus: move focus into the dialog on open, keep Tab inside it, and
 * hand focus back to whatever opened it when the dialog unmounts.
 */
export function useDialogFocus(ref: RefObject<HTMLElement | null>): void {
  const openerRef = useRef<HTMLElement | null | undefined>(undefined);
  const liveRef = useRef(false);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null) {
      return;
    }
    liveRef.current = true;
    // Captured once: React Strict Mode re-runs this effect with focus already
    // inside the dialog, which would otherwise make the dialog its own opener.
    if (openerRef.current === undefined) {
      openerRef.current =
        document.activeElement instanceof HTMLElement &&
        document.activeElement !== document.body
          ? document.activeElement
          : recentlyActivated();
    }
    const opener = openerRef.current;
    (focusables(dialog)[0] ?? dialog).focus();

    function onKey(event: KeyboardEvent) {
      if (event.key !== "Tab" || dialog === null) {
        return;
      }
      const items = focusables(dialog);
      const first = items[0];
      const last = items.at(-1);
      if (first === undefined || last === undefined) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const active = document.activeElement;
      const outside = !(active instanceof Node) || !dialog.contains(active);
      if (event.shiftKey && (outside || active === first)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (outside || active === last)) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      liveRef.current = false;
      if (opener?.isConnected === true) {
        opener.focus();
      }
      // Phone sheets mark the shell inert while open and clear it in a sibling
      // cleanup; focus() on an inert opener is a no-op. A microtask runs after
      // every cleanup of this commit, and is skipped when Strict Mode re-ran
      // the effect straight away.
      queueMicrotask(() => {
        if (
          !liveRef.current &&
          opener?.isConnected === true &&
          document.activeElement !== opener
        ) {
          opener.focus();
        }
      });
    };
  }, [ref]);
}
