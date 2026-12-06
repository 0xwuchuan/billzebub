import { useEffect } from "react";

const DEFAULT_SELECTORS = [".rail", ".topbar", ".stage"];

/** While a phone overlay is open, the shell behind it cannot be reached. */
export function useBackgroundInert(
  active: boolean,
  selectors: readonly string[] = DEFAULT_SELECTORS,
): void {
  useEffect(() => {
    if (!active) {
      return;
    }
    const nodes = selectors.flatMap((selector) => [
      ...document.querySelectorAll<HTMLElement>(selector),
    ]);
    for (const node of nodes) {
      node.setAttribute("inert", "");
    }
    return () => {
      for (const node of nodes) {
        node.removeAttribute("inert");
      }
    };
  }, [active, selectors]);
}
