import type { FinancialAccount } from "../../api";
import { colourToken, last4Label, resolveCardColour } from "../../lib/cardDue";

export function CardFace({
  account,
  selected = false,
  onOpen,
}: {
  account: FinancialAccount;
  selected?: boolean;
  onOpen: () => void;
}) {
  const colour = resolveCardColour(account);
  const last4 = last4Label(account.last4) ?? "•••• —";
  return (
    <button
      className={`card-face${selected ? " is-selected" : ""}`}
      type="button"
      style={{ ["--card-colour" as string]: colourToken(colour) }}
      title={account.display_name}
      aria-label={`${account.display_name} ${last4}`}
      onClick={onOpen}
    >
      <div className="card-face-top">
        <span className="card-face-issuer" dir="auto">
          {account.institution}
        </span>
        <span className="card-face-network">
          {account.card_payment?.network ?? ""}
        </span>
      </div>
      <div className="card-face-bottom">
        <span className="card-face-name" dir="auto">
          {account.display_name}
        </span>
        <span className="card-face-last4">{last4}</span>
      </div>
    </button>
  );
}

export function GhostCardFace({ onAdd }: { onAdd: () => void }) {
  return (
    <button className="card-face is-ghost" type="button" onClick={onAdd}>
      Add card
    </button>
  );
}
