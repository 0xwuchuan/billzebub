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
  return isBareKey(event, key) && !dialogIsOpen();
}
