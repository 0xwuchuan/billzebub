import type { FinancialAccount } from "../../api";
import {
  last4Label,
  resolveCardColour,
  type CardColour,
} from "../../lib/cardDue";
import { cardFaceVars } from "../../lib/cardFaceStyle";

export function CardFace({
  account,
  selected = false,
  preview,
  onOpen,
}: {
  account: FinancialAccount;
  selected?: boolean;
  preview?: {
    display_name?: string;
    institution?: string;
    last4?: string | null;
    network?: string | null;
    colour?: Exclude<CardColour, "auto">;
  };
  onOpen?: () => void;
}) {
  const colour = preview?.colour ?? resolveCardColour(account);
  const name = preview?.display_name ?? account.display_name;
  const issuer = preview?.institution ?? account.institution;
  const last4 = last4Label(preview?.last4 ?? account.last4) ?? "•••• —";
  const network = preview?.network ?? account.card_payment?.network ?? "";
  const className = `card-face${selected ? " is-selected" : ""}`;
  const body = (
    <>
      <div className="card-face-top">
        <span className="card-face-issuer" dir="auto">
          {issuer}
        </span>
        <span className="card-face-network">{network}</span>
      </div>
      <div className="card-face-bottom">
        <span className="card-face-name" dir="auto">
          {name}
        </span>
        <span className="card-face-last4">{last4}</span>
      </div>
    </>
  );
  if (onOpen === undefined) {
    return (
      <div className={className} style={cardFaceVars(colour)} title={name}>
        {body}
      </div>
    );
  }
  return (
    <button
      className={className}
      type="button"
      style={cardFaceVars(colour)}
      title={name}
      aria-label={`${name} ${last4}`}
      onClick={onOpen}
    >
      {body}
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
