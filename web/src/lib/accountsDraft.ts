import type { CreateFinancialAccountInput, StatementAdapter } from "../api";
import type { CardConfigDraft } from "../components/accounts/CardConfig";

export function draftToCreateInput(
  draft: CardConfigDraft,
  adapters: StatementAdapter[],
): CreateFinancialAccountInput {
  const adapter = adapters.find((item) => item.key === draft.adapter_key);
  const institution = (adapter?.institution ?? draft.institution ?? "card")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  const slug = draft.display_name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  const last4 = draft.last4.replace(/\D/g, "").slice(-4);
  const input: CreateFinancialAccountInput = {
    slug: slug === "" ? "card" : slug,
    display_name: draft.display_name.trim(),
    institution: institution === "" ? "card" : institution,
    kind: "credit_card",
    default_currency: "SGD",
  };
  if (draft.adapter_key !== "") {
    input.statement_adapter_key = draft.adapter_key;
  }
  if (last4 !== "") {
    input.statement_account_identifier = last4;
  }
  return input;
}
