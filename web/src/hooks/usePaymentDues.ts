import { useCallback, useEffect, useState } from "react";

import {
  getPaymentDues,
  markPaymentDuePaid,
  patchPaymentDue,
  resetPaymentDue,
  undoPaymentDuePaid,
  type PaymentDue,
} from "../api";
import {
  duesForShot,
  readCardDueShot,
  type CardDueShot,
} from "../dev/cardDueFixture";
import { useFixtureMode } from "../dev/fixtureMode";

const UNDO_MS = 10_000;

export type DueNotice = {
  message: string;
  undo?: () => void;
};

export function usePaymentDues(onNotice: (notice: DueNotice) => void): {
  dues: PaymentDue[];
  loading: boolean;
  markPaid: (
    id: string,
    paidAmount?: string | null,
    name?: string,
  ) => Promise<void>;
  undoPaid: (id: string) => Promise<void>;
  saveDue: (
    id: string,
    patch: {
      due_date?: string;
      statement_balance?: string | null;
      minimum_due?: string | null;
    },
  ) => Promise<void>;
  resetDue: (id: string) => Promise<void>;
  reload: () => Promise<void>;
} {
  const fixtureMode = useFixtureMode();
  const shot: CardDueShot =
    fixtureMode === "empty"
      ? "empty-accounts"
      : fixtureMode === "one"
        ? "mixed"
        : readCardDueShot();
  const fixture = import.meta.env.DEV && fixtureMode !== null;
  const [dues, setDues] = useState<PaymentDue[]>(
    fixture ? duesForShot(shot) : [],
  );
  const [loading, setLoading] = useState(!fixture);

  const reload = useCallback(async () => {
    if (fixture) {
      return;
    }
    try {
      setDues(await getPaymentDues());
    } catch {
      setDues([]);
    }
  }, [fixture]);

  useEffect(() => {
    if (fixture) {
      return;
    }
    let cancelled = false;
    void getPaymentDues()
      .then((items) => {
        if (!cancelled) {
          setDues(items);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setDues([]);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [fixture]);

  const replace = (updated: PaymentDue) => {
    setDues((current) => {
      const exists = current.some((item) => item.id === updated.id);
      if (!exists) {
        return [...current, updated];
      }
      return current.map((item) => (item.id === updated.id ? updated : item));
    });
  };

  async function markPaid(
    id: string,
    paidAmount?: string | null,
    name?: string,
  ) {
    const previous = dues.find((item) => item.id === id);
    if (previous === undefined || previous.status === "paid") {
      return;
    }
    const optimistic: PaymentDue = {
      ...previous,
      status: "paid",
      paid_at: new Date().toISOString(),
      paid_amount: paidAmount ?? previous.statement_balance,
    };
    replace(optimistic);
    onNotice({
      message: name ? `${name} marked paid` : "Marked paid",
      undo: () => {
        void undoPaid(id);
      },
    });
    if (fixture) {
      return;
    }
    try {
      replace(await markPaymentDuePaid(id, paidAmount));
    } catch {
      replace(previous);
      onNotice({ message: "Couldn't mark that payment paid." });
    }
  }

  async function undoPaid(id: string) {
    const previous = dues.find((item) => item.id === id);
    if (fixture) {
      if (previous !== undefined) {
        replace({
          ...previous,
          status: "upcoming",
          paid_at: null,
          paid_amount: null,
        });
      }
      return;
    }
    try {
      replace(await undoPaymentDuePaid(id));
    } catch {
      onNotice({ message: "Couldn't undo that payment." });
    }
  }

  async function saveDue(
    id: string,
    patch: {
      due_date?: string;
      statement_balance?: string | null;
      minimum_due?: string | null;
    },
  ) {
    if (fixture) {
      const previous = dues.find((item) => item.id === id);
      if (previous !== undefined) {
        replace({
          ...previous,
          ...patch,
          source: {
            due_date:
              patch.due_date !== undefined
                ? "edited"
                : previous.source.due_date,
            statement_balance:
              patch.statement_balance !== undefined
                ? "edited"
                : previous.source.statement_balance,
            minimum_due:
              patch.minimum_due !== undefined
                ? "edited"
                : previous.source.minimum_due,
          },
        });
      }
      return;
    }
    replace(await patchPaymentDue(id, patch));
  }

  async function resetDue(id: string) {
    if (fixture) {
      return;
    }
    replace(await resetPaymentDue(id));
  }

  return { dues, loading, markPaid, undoPaid, saveDue, resetDue, reload };
}

export { UNDO_MS };
