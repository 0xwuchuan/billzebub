import { useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useBackgroundInert } from "../../hooks/useBackgroundInert";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import { CloseIcon } from "../icons";

export function AccountsOverlay({
  narrow,
  titleId,
  title,
  subtitle,
  onClose,
  children,
  footer,
  labelledBy = true,
}: {
  narrow: boolean;
  titleId: string;
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  labelledBy?: boolean;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  useDialogFocus(panelRef);
  useBackgroundInert(narrow);

  const node = (
    <>
      <button
        className={
          narrow ? "accounts-sheet-backdrop" : "accounts-drawer-backdrop"
        }
        type="button"
        aria-label="Close"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        className={narrow ? "accounts-sheet" : "accounts-drawer"}
        role="dialog"
        tabIndex={-1}
        aria-modal="true"
        aria-labelledby={labelledBy ? titleId : undefined}
        aria-label={labelledBy ? undefined : title}
      >
        {narrow ? <div className="accounts-sheet-handle" /> : null}
        <div className="accounts-config-head">
          <div>
            <h2 id={titleId}>{title}</h2>
            {subtitle !== undefined ? (
              <p className="muted">{subtitle}</p>
            ) : null}
          </div>
          <button
            className="icon-btn accounts-config-close"
            type="button"
            onClick={onClose}
          >
            <CloseIcon />
            <span className="sr-only">Close</span>
          </button>
        </div>
        {children}
        {footer}
      </div>
    </>
  );

  return createPortal(node, document.body);
}
