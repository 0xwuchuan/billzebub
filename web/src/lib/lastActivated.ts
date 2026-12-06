/** iOS Safari does not focus a button on tap, so `document.activeElement` is
 * BODY when a sheet opens. Remember the control that was just activated so a
 * dialog can hand focus back to it. */

const CONTROL = 'button, a[href], [role="button"], summary, [tabindex]';
const FRESH_MS = 1500;

let last: { element: HTMLElement; at: number } | null = null;

if (typeof document !== "undefined") {
  document.addEventListener(
    "click",
    (event) => {
      const control =
        event.target instanceof Element ? event.target.closest(CONTROL) : null;
      if (control instanceof HTMLElement) {
        last = { element: control, at: Date.now() };
      }
    },
    true,
  );
}

export function recentlyActivated(): HTMLElement | null {
  if (last === null || Date.now() - last.at > FRESH_MS) {
    return null;
  }
  return last.element;
}
