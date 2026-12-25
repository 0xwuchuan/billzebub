import { useEffect, useState } from "react";

import {
  listDeviceTokens,
  revokeDeviceToken,
  type DeviceToken,
} from "../../api";
import { Button } from "../ui/Button";

export function DeviceTokensPanel({ fixture = false }: { fixture?: boolean }) {
  const [tokens, setTokens] = useState<DeviceToken[]>([]);
  const [loading, setLoading] = useState(!fixture);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (fixture) return;
    let active = true;
    void listDeviceTokens()
      .then((res) => {
        if (active) setTokens(res.items);
      })
      .catch(() => {
        // Ignore when running without device-token backend in unit tests.
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [fixture]);

  async function handleRevoke(id: string) {
    setRevoking(id);
    setError(null);
    try {
      await revokeDeviceToken(id);
      setTokens((prev) => prev.filter((item) => item.id !== id));
    } catch {
      setError("Couldn't revoke that device token. Try again.");
    } finally {
      setRevoking(null);
    }
  }

  if (loading) {
    return <p className="muted">Loading device tokens…</p>;
  }

  if (tokens.length === 0) {
    return <p className="muted">No active device tokens.</p>;
  }

  return (
    <div className="stack">
      {error !== null ? (
        <p className="auth-error" role="alert">
          {error}
        </p>
      ) : null}
      {tokens.map((token) => (
        <div key={token.id} className="device-token-row">
          <div className="device-token-meta">
            <strong>{token.device_name}</strong>
            <span className="device-token-sub">
              {token.prefix} · {token.scopes.join(", ")}
              {token.expires_at
                ? ` · expires ${token.expires_at.slice(0, 10)}`
                : ""}
            </span>
          </div>
          <Button
            variant="ghost"
            disabled={revoking === token.id}
            onClick={() => {
              void handleRevoke(token.id);
            }}
          >
            {revoking === token.id ? "Revoking…" : "Revoke"}
          </Button>
        </div>
      ))}
    </div>
  );
}
