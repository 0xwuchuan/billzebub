export type Money = {
  amount: string;
  currency: string;
};

export type Category = {
  id: string;
  name: string;
  parent_id: string | null;
  active: boolean;
  description?: string | null;
  version?: number;
};

export type CategoryPatch = {
  name?: string;
  parent_id?: string | null;
  active?: boolean;
};

export type MerchantRule = {
  normalized_key: string;
  category_id: string;
  category_name: string;
  source: "owner" | "jev";
  label?: string;
};

export type MerchantGroupTransaction = {
  transaction_id: string;
  review_id: string;
  version: number;
  counterparty: string;
  amount: string;
  currency: string;
  effective_date: string;
  kind: string;
};

export type MerchantGroup = {
  normalized_key: string;
  label: string;
  count: number;
  etag: string;
  transactions: MerchantGroupTransaction[];
};

export type MerchantApplyResult = {
  normalized_key: string;
  label: string;
  category_id: string;
  applied: { transaction_id: string; version: number }[];
  excluded_transaction_ids: string[];
  memory: MerchantRule | null;
  undo_etag: string;
};

export type OwnerIdentity = {
  login: string;
  name: string;
};

export type FinancialAccountAlias = {
  id: string;
  alias_kind: string;
  display_label: string;
};

export type NextDue = {
  date: string;
  source: string;
};

export type CardPaymentConfig = {
  network: string | null;
  colour: string | null;
  statement_close_day: number | null;
  due_rule_kind: "fixed_day" | "days_after_close" | null;
  due_day_of_month: number | null;
  due_days_after_close: number | null;
  reminders_enabled: boolean;
  remind_on_due_day: boolean;
  remind_when_overdue: boolean;
  reminder_lead_days: number[];
  next_due: NextDue[];
};

export type FinancialAccount = {
  id: string;
  slug: string;
  display_name: string;
  institution: string;
  kind: "credit_card" | "paylah" | string;
  default_currency: string;
  statement_adapter_key: string | null;
  active: boolean;
  password_configured: boolean;
  inbox_ready: boolean;
  aliases: FinancialAccountAlias[];
  last4?: string | null;
  card_payment?: CardPaymentConfig | null;
};

export type PaymentDueSource = {
  due_date: string;
  statement_balance: string;
  minimum_due: string;
};

export type PaymentDue = {
  id: string;
  financial_account_id: string;
  due_date: string;
  statement_balance: string | null;
  minimum_due: string | null;
  currency: string;
  paid_at: string | null;
  paid_amount: string | null;
  status: "upcoming" | "due_today" | "overdue" | "paid";
  source: PaymentDueSource;
};

export type PushDevice = {
  id: string;
  name: string;
  created_at: string;
  last_success_at: string | null;
  disabled_at?: string | null;
  user_agent: string | null;
  endpoint_hash?: string | null;
};

export type VapidPublicKey = {
  enabled: boolean;
  public_key: string | null;
};

export type StatementAdapter = {
  key: string;
  institution: string;
  kind: string;
};

export type IntegrationToken = {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
};

export type IssuedToken = IntegrationToken & {
  plaintext: string;
};

export type TransactionReview = {
  id: string;
  condition_code: string;
  severity: "attention" | "blocking";
  version: number;
  allowed_decisions: string[];
};

export type Transaction = {
  id: string;
  version: number;
  financial_account: { id: string; name: string };
  counterparty: string;
  posted_amount: Money;
  authorized_amount: Money | null;
  effective_date: string;
  kind: string;
  category_splits: Array<{ id: string; name: string; amount: Money }>;
  reviews: TransactionReview[];
};

export type TransactionPage = {
  items: Transaction[];
  next_cursor: string | null;
};

export type AmbiguousMatchCounterparty = {
  raw: string | null;
  normalized: string | null;
};

export type AmbiguousMatchOccurredAt = {
  date: string | null;
  time: string | null;
  timezone: string;
};

export type AmbiguousMatchSource = "wallet" | "paylah";

export type AmbiguousMatchProvisional = {
  claim_id: string;
  counterparty: AmbiguousMatchCounterparty;
  amount: string | null;
  currency: string | null;
  occurred_at: AmbiguousMatchOccurredAt;
  last4: string | null;
  source: AmbiguousMatchSource | null;
};

export type AmbiguousMatchCriterionName =
  "financial_account" | "amount" | "date" | "counterparty" | "other";

export type AmbiguousMatchReason = {
  criterion: AmbiguousMatchCriterionName;
  passed: boolean;
  code: string;
};

export type AmbiguousMatchCandidate = {
  statement_claim_id: string;
  claim_id: string;
  score: number;
  reasons: string[];
  raw_description: string | null;
  normalized_counterparty: string | null;
  amount: string | null;
  currency: string | null;
  posted_date: string | null;
  transaction_date: string | null;
  last4: string | null;
  statement_id: string | null;
  statement_identity: string | null;
  statement_label: string | null;
  issuer: string | null;
  period_start: string | null;
  period_end: string | null;
  amount_delta: string | null;
  day_delta: number | null;
  match_reasons: AmbiguousMatchReason[];
  matched_to?: string | null;
};

export type AmbiguousMatchContext = {
  candidate_count: number;
  provisional: AmbiguousMatchProvisional;
  candidates: AmbiguousMatchCandidate[];
};

export type Review = {
  id: string;
  subject_type: string;
  subject_id: string;
  condition_code: string;
  severity: "attention" | "blocking";
  status: "pending" | "resolved" | "cancelled";
  version: number;
  allowed_decisions: string[];
  context: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type ReviewPage = {
  items: Review[];
  next_cursor: string | null;
};

export type ImportRecord = {
  id: string;
  source_artifact_id: string;
  financial_account_id: string | null;
  financial_account_name: string | null;
  status: string;
  adapter_key: string | null;
  parser_version: string;
  statement_date: string | null;
  period_start: string | null;
  period_end: string | null;
  candidate_row_count: number | null;
  claim_count: number;
  failure_code: string | null;
  validation_report: Record<string, unknown>;
  duplicate_arrivals: number;
  active_review_id: string | null;
  supersedes_extraction_id: string | null;
  created_at: string;
  accepted_at: string | null;
  dismissed_at: string | null;
};

export type ImportPage = {
  items: ImportRecord[];
};

export type CoverageStatus = "present" | "missing" | "partial";

export type StatementCoverageMonth = {
  month: string;
  status: CoverageStatus;
};

export type StatementCoverageAccount = {
  id: string;
  display_name: string;
  slug: string;
  months: StatementCoverageMonth[];
};

export type StatementCoverageReport = {
  as_of: string;
  timezone: string;
  window_months: number;
  accounts: StatementCoverageAccount[];
};

export type RecurringCadence = "weekly" | "monthly" | "yearly" | "custom_days";

export type RecurringStatus =
  "proposed" | "active" | "paused" | "ended" | "dismissed";

export type RecurringSource = "detected" | "manual";

export type RecurringSeries = {
  id: string;
  counterparty: string;
  amount: Money;
  amount_min: Money | null;
  amount_max: Money | null;
  cadence: RecurringCadence;
  interval_days: number | null;
  next_expected_date: string;
  category_id: string | null;
  primary_account_id: string | null;
  status: RecurringStatus;
  source: RecurringSource;
  confidence: string | null;
  last_matched_tx_id: string | null;
  last_amount: Money;
  linked_count: number;
  missed: boolean;
  notes: string | null;
  cluster_key: string;
};

export type RecurringSummary = {
  month: string;
  total: Money;
  upcoming: RecurringSeries[];
};

export type RecurringPatch = {
  counterparty?: string;
  amount?: string;
  currency?: string;
  cadence?: RecurringCadence;
  interval_days?: number | null;
  next_expected_date?: string;
  category_id?: string | null;
  primary_account_id?: string | null;
  status?: "active" | "paused" | "ended";
};

export type RecurringCreateInput = {
  counterparty: string;
  amount: string;
  currency: string;
  cadence: RecurringCadence;
  next_expected_date: string;
  interval_days?: number;
  category_id?: string;
  primary_account_id?: string;
};

export type CreateFinancialAccountInput = {
  slug: string;
  display_name: string;
  institution: string;
  kind: "credit_card" | "paylah";
  default_currency: string;
  statement_adapter_key?: string;
  statement_account_identifier?: string;
  statement_password_secret?: string;
};

export class ApiError extends Error {
  code: string | null;
  retryAfter: number | null;

  constructor(
    message: string,
    code: string | null = null,
    retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

export async function getWhoami(): Promise<OwnerIdentity> {
  return request<OwnerIdentity>("/api/v1/whoami");
}

export async function getTransactions(
  cursor?: string,
): Promise<TransactionPage> {
  const query =
    cursor === undefined ? "" : `?cursor=${encodeURIComponent(cursor)}`;
  return request<TransactionPage>(`/api/v1/transactions${query}`);
}

export async function getReviews(): Promise<ReviewPage> {
  return request<ReviewPage>("/api/v1/reviews");
}

export async function getImports(
  includeDismissed = false,
): Promise<ImportPage> {
  const query = includeDismissed ? "?include_dismissed=true" : "";
  return request<ImportPage>(`/api/v1/imports${query}`);
}

export async function getStatementCoverage(): Promise<StatementCoverageReport> {
  return request<StatementCoverageReport>("/api/v1/statement-coverage");
}

export async function getImport(extractionId: string): Promise<ImportRecord> {
  return request<ImportRecord>(
    `/api/v1/imports/${encodeURIComponent(extractionId)}`,
  );
}

export async function dismissImport(
  extractionId: string,
): Promise<ImportRecord> {
  return request<ImportRecord>(
    `/api/v1/imports/${encodeURIComponent(extractionId)}/dismiss`,
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({}),
    },
  );
}

export async function dismissFailedImports(): Promise<{
  dismissed_count: number;
}> {
  return request<{ dismissed_count: number }>(
    "/api/v1/imports/dismiss-failed",
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({}),
    },
  );
}

export async function getCategories(): Promise<{ items: Category[] }> {
  return request<{ items: Category[] }>("/api/v1/categories");
}

export async function updateCategory(
  category: Category,
  patch: CategoryPatch,
): Promise<Category> {
  const version = category.version ?? 1;
  return request<Category>(`/api/v1/categories/${category.id}`, {
    method: "PATCH",
    headers: mutationHeaders(`"category:${category.id}:v${version}"`),
    body: JSON.stringify(patch),
  });
}

export async function createCategory(
  name: string,
  parentId?: string,
): Promise<Category> {
  return request<Category>("/api/v1/categories", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({
      name,
      parent_id: parentId === undefined ? null : parentId,
    }),
  });
}

export async function getFinancialAccounts(): Promise<{
  items: FinancialAccount[];
}> {
  return request<{ items: FinancialAccount[] }>("/api/v1/financial-accounts");
}

export async function createFinancialAccount(
  input: CreateFinancialAccountInput,
): Promise<FinancialAccount> {
  return request<FinancialAccount>("/api/v1/financial-accounts", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify(input),
  });
}

export async function patchFinancialAccount(
  accountId: string,
  patch: {
    display_name?: string;
    active?: boolean;
    statement_account_identifier?: string;
    card_payment?: Partial<CardPaymentConfig> | null;
  },
): Promise<FinancialAccount> {
  return request<FinancialAccount>(`/api/v1/financial-accounts/${accountId}`, {
    method: "PATCH",
    headers: mutationHeaders(),
    body: JSON.stringify(patch),
  });
}

export async function getPaymentDues(
  accountId?: string,
): Promise<PaymentDue[]> {
  const query =
    accountId === undefined
      ? ""
      : `?account_id=${encodeURIComponent(accountId)}`;
  return request<PaymentDue[]>(`/api/v1/payment-dues${query}`);
}

export async function getPaymentDue(id: string): Promise<PaymentDue> {
  return request<PaymentDue>(`/api/v1/payment-dues/${id}`);
}

export async function patchPaymentDue(
  id: string,
  patch: {
    due_date?: string;
    statement_balance?: string | null;
    minimum_due?: string | null;
  },
): Promise<PaymentDue> {
  return request<PaymentDue>(`/api/v1/payment-dues/${id}`, {
    method: "PATCH",
    headers: mutationHeaders(),
    body: JSON.stringify(patch),
  });
}

export async function markPaymentDuePaid(
  id: string,
  paidAmount?: string | null,
): Promise<PaymentDue> {
  return request<PaymentDue>(`/api/v1/payment-dues/${id}/paid`, {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify(
      paidAmount === undefined ? {} : { paid_amount: paidAmount },
    ),
  });
}

export async function undoPaymentDuePaid(id: string): Promise<PaymentDue> {
  return request<PaymentDue>(`/api/v1/payment-dues/${id}/undo-paid`, {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({}),
  });
}

export async function resetPaymentDue(id: string): Promise<PaymentDue> {
  return request<PaymentDue>(`/api/v1/payment-dues/${id}/reset`, {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({}),
  });
}

export async function getVapidPublicKey(): Promise<VapidPublicKey> {
  return request<VapidPublicKey>("/api/v1/push/vapid-public-key");
}

export async function getPushSubscriptions(): Promise<PushDevice[]> {
  return request<PushDevice[]>("/api/v1/push-subscriptions");
}

export async function createPushSubscription(input: {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  user_agent?: string;
}): Promise<PushDevice> {
  return request<PushDevice>("/api/v1/push-subscriptions", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify(input),
  });
}

export async function deletePushSubscription(id: string): Promise<void> {
  await request<void>(`/api/v1/push-subscriptions/${id}`, {
    method: "DELETE",
    headers: mutationHeaders(),
  });
}

export async function testPushSubscription(
  id: string,
): Promise<{ sent: boolean }> {
  return request<{ sent: boolean }>(`/api/v1/push-subscriptions/${id}/test`, {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({}),
  });
}

export async function createWalletAlias(
  accountId: string,
  cardLabel: string,
): Promise<FinancialAccountAlias> {
  return request<FinancialAccountAlias>(
    `/api/v1/financial-accounts/${accountId}/aliases`,
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({
        kind: "apple_wallet_card",
        card_label: cardLabel,
      }),
    },
  );
}

export async function getStatementAdapters(): Promise<{
  items: StatementAdapter[];
}> {
  return request<{ items: StatementAdapter[] }>("/api/v1/statement-adapters");
}

export async function getTokens(): Promise<{ items: IntegrationToken[] }> {
  return request<{ items: IntegrationToken[] }>("/api/v1/tokens");
}

export async function issueToken(input: {
  name: string;
  kind: "integration" | "agent";
  scopes: string[];
}): Promise<IssuedToken> {
  return request<IssuedToken>("/api/v1/tokens", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify(input),
  });
}

export async function rotateToken(tokenId: string): Promise<IssuedToken> {
  return request<IssuedToken>(`/api/v1/tokens/${tokenId}/rotate`, {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({}),
  });
}

export async function revokeToken(
  tokenId: string,
): Promise<{ id: string; revoked: boolean }> {
  return request<{ id: string; revoked: boolean }>(
    `/api/v1/tokens/${tokenId}/revoke`,
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({}),
    },
  );
}

export async function getRecurrings(
  status?: RecurringStatus,
): Promise<{ items: RecurringSeries[] }> {
  const query =
    status === undefined ? "" : `?status=${encodeURIComponent(status)}`;
  return request<{ items: RecurringSeries[] }>(`/api/v1/recurrings${query}`);
}

export async function getProposedRecurrings(): Promise<{
  items: RecurringSeries[];
}> {
  return request<{ items: RecurringSeries[] }>("/api/v1/recurrings/proposed");
}

export async function getRecurringSummary(
  limit = 3,
): Promise<RecurringSummary> {
  return request<RecurringSummary>(`/api/v1/recurrings/summary?limit=${limit}`);
}

export async function createRecurring(
  input: RecurringCreateInput,
): Promise<RecurringSeries> {
  return request<RecurringSeries>("/api/v1/recurrings", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify(input),
  });
}

export async function updateRecurring(
  seriesId: string,
  patch: RecurringPatch,
): Promise<RecurringSeries> {
  return request<RecurringSeries>(
    `/api/v1/recurrings/${encodeURIComponent(seriesId)}`,
    {
      method: "PATCH",
      headers: mutationHeaders(),
      body: JSON.stringify(patch),
    },
  );
}

export async function dismissRecurring(
  seriesId: string,
): Promise<RecurringSeries> {
  return request<RecurringSeries>(
    `/api/v1/recurrings/${encodeURIComponent(seriesId)}/dismiss`,
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({}),
    },
  );
}

export async function categorizeTransaction(
  transaction: Transaction,
  categoryId: string,
): Promise<Transaction> {
  return request<Transaction>(
    `/api/v1/transactions/${transaction.id}/category`,
    {
      method: "PUT",
      headers: mutationHeaders(transactionEtag(transaction)),
      body: JSON.stringify({ category_id: categoryId }),
    },
  );
}

export async function listMerchantGroups(): Promise<{
  items: MerchantGroup[];
}> {
  return request<{ items: MerchantGroup[] }>("/api/v1/reviews/merchant-groups");
}

export async function listMerchantRules(): Promise<{ items: MerchantRule[] }> {
  return request<{ items: MerchantRule[] }>("/api/v1/merchant-memory");
}

export async function applyMerchantGroup(input: {
  normalizedKey: string;
  categoryId: string;
  excludeTransactionIds: string[];
  etag: string;
  remember: boolean;
}): Promise<MerchantApplyResult> {
  return request<MerchantApplyResult>("/api/v1/reviews/merchant-groups/apply", {
    method: "POST",
    headers: mutationHeaders(input.etag),
    body: JSON.stringify({
      normalized_key: input.normalizedKey,
      category_id: input.categoryId,
      exclude_transaction_ids: input.excludeTransactionIds,
      remember: input.remember,
    }),
  });
}

export async function forgetMerchantRule(normalizedKey: string): Promise<void> {
  await request("/api/v1/merchant-memory/forget", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({ normalized_key: normalizedKey }),
  });
}

export async function undoMerchantGroup(input: {
  normalizedKey: string;
  categoryId: string;
  transactions: { transaction_id: string; version: number }[];
  excludedTransactionIds: string[];
  etag: string;
}): Promise<{
  restored_transaction_ids: string[];
  memory: MerchantRule | null;
}> {
  return request("/api/v1/reviews/merchant-groups/undo", {
    method: "POST",
    headers: mutationHeaders(input.etag),
    body: JSON.stringify({
      normalized_key: input.normalizedKey,
      category_id: input.categoryId,
      transactions: input.transactions,
      excluded_transaction_ids: input.excludedTransactionIds,
    }),
  });
}

export async function decideReview(
  review: Review,
  choice: string,
): Promise<Review> {
  return request<Review>(`/api/v1/reviews/${review.id}/decisions`, {
    method: "POST",
    headers: mutationHeaders(reviewEtag(review)),
    body: JSON.stringify({ choice }),
  });
}

function mutationHeaders(ifMatch?: string): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Billzebub-CSRF": "bzb-spa",
  };
  if (ifMatch !== undefined) {
    headers["If-Match"] = ifMatch;
  }
  return headers;
}

function transactionEtag(transaction: Transaction): string {
  return `"transaction:${transaction.id}:v${transaction.version}"`;
}

function reviewEtag(review: Review): string {
  return `"review:${review.id}:v${review.version}"`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...init?.headers },
  });
  if (!response.ok) {
    throw await apiErrorFrom(response);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const text = await response.text();
  if (text === "") {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}

const TEST_PUSH_ERRORS: Record<string, string> = {
  subscription_not_found: "This device is no longer subscribed.",
  subscription_disabled: "Notifications for this device are disabled.",
  push_not_configured: "Push is not configured on the server.",
  push_delivery_failed: "Couldn't send a test notification. Try again.",
  subscription_gone: "This device needs re-enabling.",
};

async function apiErrorFrom(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as {
      title?: unknown;
      detail?: unknown;
      next_step?: unknown;
      code?: unknown;
    };
    const detail = typeof body.detail === "string" ? body.detail : null;
    // Bill's problem+json carries the machine code in "detail".
    const code =
      (typeof body.code === "string" && body.code) ||
      (detail !== null && detail !== "" ? detail : null);
    const retryHeader = Number(response.headers.get("Retry-After"));
    const retryAfter =
      Number.isFinite(retryHeader) && retryHeader > 0 ? retryHeader : null;
    if (code !== null && code in TEST_PUSH_ERRORS) {
      return new ApiError(TEST_PUSH_ERRORS[code] ?? code, code, retryAfter);
    }
    if (typeof body.title === "string" && body.title !== "") {
      if (body.next_step === "configure_via_setup") {
        return new ApiError(
          `${body.title}. Open Settings to continue.`,
          code,
          retryAfter,
        );
      }
      return new ApiError(body.title, code, retryAfter);
    }
    if (detail !== null && detail !== "") {
      return new ApiError(detail, code, retryAfter);
    }
  } catch {
    return new ApiError(
      "The workspace could not complete that request. Refresh and try again.",
    );
  }
  return new ApiError(
    "The workspace could not complete that request. Refresh and try again.",
  );
}

export type AuthConfig = {
  platform_auth_enabled: boolean;
  turnstile_site_key: string | null;
  apps_shell_url: string;
  tailscale_header_auth_enabled: boolean;
};

export type SigninRequestCodeResult = {
  status: string;
  resend_in_s: number;
  expires_in_s: number;
};

export type SigninVerifyResult = {
  user: {
    id: string;
    email: string;
    display_name: string;
  };
};

export type DeviceToken = {
  id: string;
  prefix: string;
  name: string;
  device_name: string;
  audience: string;
  scopes: string[];
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
};

export async function getAuthConfig(): Promise<AuthConfig> {
  return request<AuthConfig>("/api/auth/config");
}

export async function requestBillSigninCode(
  email: string,
  turnstileToken: string | null,
): Promise<SigninRequestCodeResult> {
  return request<SigninRequestCodeResult>("/api/auth/signin/request-code", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({ email, turnstile_token: turnstileToken }),
  });
}

export async function verifyBillSigninCode(
  email: string,
  code: string,
): Promise<SigninVerifyResult> {
  return request<SigninVerifyResult>("/api/auth/signin/verify-code", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({ email, code }),
  });
}

export async function signOutBill(): Promise<void> {
  await request<void>("/api/auth/signout", {
    method: "POST",
    headers: mutationHeaders(),
    body: JSON.stringify({}),
  });
}

export async function listDeviceTokens(): Promise<{ items: DeviceToken[] }> {
  return request<{ items: DeviceToken[] }>("/api/v1/device-tokens");
}

export async function revokeDeviceToken(
  tokenId: string,
): Promise<{ id: string; revoked: boolean }> {
  return request<{ id: string; revoked: boolean }>(
    "/api/v1/device-tokens/" + encodeURIComponent(tokenId) + "/revoke",
    {
      method: "POST",
      headers: mutationHeaders(),
      body: JSON.stringify({}),
    },
  );
}
