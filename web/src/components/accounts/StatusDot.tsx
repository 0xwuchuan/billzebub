import type { PaymentStatus } from "../../lib/cardDue";

export function StatusDot({ status }: { status: PaymentStatus | "none" }) {
  return <span className={`status-dot is-${status}`} aria-hidden="true" />;
}
