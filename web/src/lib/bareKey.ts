const EDITABLE = new Set(["INPUT", "TEXTAREA", "SELECT"]);

export function focusIsInInput(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  if (target.isContentEditable) {
    return true;
  }
  return EDITABLE.has(target.tagName);
}

const INTERACTIVE = 'button, a[href], summary, [role="button"], [role="link"]';

/** Focus is on something that handles Enter/Space itself (button, link, ...). */
export function targetIsInteractive(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest(INTERACTIVE) !== null;
}

export function hasKeyModifier(event: KeyboardEvent): boolean {
  return event.ctrlKey || event.metaKey || event.altKey;
}

export function dialogIsOpen(root: ParentNode = document): boolean {
  return (
    root.querySelector('[role="dialog"][aria-modal="true"], dialog[open]') !==
    null
  );
}

/** Bare letter/arrow key: no ctrl/meta/alt, and not while typing in a field. */
export function isBareKey(event: KeyboardEvent, key: string): boolean {
  if (hasKeyModifier(event)) {
    return false;
  }
  if (event.key !== key && event.key.toLowerCase() !== key.toLowerCase()) {
    return false;
  }
  return !focusIsInInput(event.target);
}

/** Page-scoped shortcut: also ignored while a dialog is open. */
export function isBarePageKey(event: KeyboardEvent, key: string): boolean {
  if (
    (event.key === "Enter" || event.key === " ") &&
    targetIsInteractive(event.target)
  ) {
    return false;
  }
  return isBareKey(event, key) && !dialogIsOpen();
}
