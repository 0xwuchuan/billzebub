import { useEffect, useRef, useState, type FormEvent } from "react";

import { trustedTurnstileScriptUrl } from "../lib/trustedTypes";
import { createPortal } from "react-dom";

import {
  ApiError,
  getAuthConfig,
  requestBillSigninCode,
  verifyBillSigninCode,
} from "../api";

const CODE_LENGTH = 6;

function digitsOnly(raw: string): string {
  return raw.normalize("NFKC").replace(/\D/g, "").slice(0, CODE_LENGTH);
}

function formatMMSS(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

declare global {
  interface Window {
    turnstile?: {
      render: (
        container: HTMLElement,
        options: {
          sitekey: string;
          theme?: "dark" | "light";
          callback: (token: string) => void;
          "expired-callback"?: () => void;
          "error-callback"?: () => void;
        },
      ) => string;
      reset?: (widgetId?: string) => void;
      remove?: (widgetId?: string) => void;
    };
  }
}

export function SignInPage() {
  const [step, setStep] = useState<"email" | "code">("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [otpError, setOtpError] = useState(false);
  const [expired, setExpired] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [resendIn, setResendIn] = useState(0);
  const [appsShellUrl, setAppsShellUrl] = useState("https://apps.wuchuan.xyz");
  const [siteKey, setSiteKey] = useState<string | null>(null);
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && window.innerWidth <= 640,
  );
  const turnstileRef = useRef<HTMLDivElement | null>(null);
  const turnstileWidget = useRef<string | null>(null);
  const [turnstileSlot, setTurnstileSlot] = useState<HTMLDivElement | null>(
    null,
  );
  const [emailRetryIn, setEmailRetryIn] = useState(0);
  const emailRetryTimer = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (emailRetryTimer.current !== null) {
        window.clearInterval(emailRetryTimer.current);
        emailRetryTimer.current = null;
      }
    };
  }, []);
  const emailRef = useRef<HTMLInputElement | null>(null);
  const otpRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    document.title =
      step === "email"
        ? "Sign in · Bill"
        : narrow
          ? "Enter your code · Bill"
          : "Check your email · Bill";
  }, [step, narrow]);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 640px)");
    const onChange = () => setNarrow(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    void getAuthConfig()
      .then((cfg) => {
        if (cfg.apps_shell_url) setAppsShellUrl(cfg.apps_shell_url);
        setSiteKey(cfg.turnstile_site_key);
      })
      .catch(() => {
        // Keep defaults if config is unavailable.
      });
  }, []);

  useEffect(() => {
    if (!siteKey || turnstileSlot === null || turnstileRef.current === null) {
      return;
    }
    const container = turnstileRef.current;
    let cancelled = false;
    const renderWidget = () => {
      if (cancelled || !window.turnstile) return;
      container.replaceChildren();
      turnstileWidget.current = window.turnstile.render(container, {
        sitekey: siteKey,
        theme: "dark",
        callback: (token) => setTurnstileToken(token),
        "expired-callback": () => setTurnstileToken(null),
        "error-callback": () => setTurnstileToken(null),
      });
    };
    const removeWidget = () => {
      cancelled = true;
      if (turnstileWidget.current !== null && window.turnstile?.remove) {
        window.turnstile.remove(turnstileWidget.current);
      }
      turnstileWidget.current = null;
    };
    if (window.turnstile) {
      renderWidget();
      return removeWidget;
    }
    const script = document.createElement("script");
    script.src = trustedTurnstileScriptUrl();
    script.async = true;
    script.defer = true;
    script.onload = renderWidget;
    document.head.append(script);
    return removeWidget;
  }, [siteKey, turnstileSlot]);

  useEffect(() => {
    if (resendIn <= 0) return;
    const id = window.setInterval(() => {
      setResendIn((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(id);
  }, [resendIn]);

  useEffect(() => {
    if (step === "email") emailRef.current?.focus();
    else otpRef.current?.focus();
  }, [step]);

  function attachTurnstileSlot(node: HTMLDivElement | null) {
    // Ignore detach of the previous step's slot; the new step attaches its own.
    if (node !== null) setTurnstileSlot(node);
  }

  function resetTurnstile() {
    // Turnstile tokens are single-use: drop the spent one and ask for a fresh one.
    setTurnstileToken(null);
    if (window.turnstile?.reset) {
      window.turnstile.reset(turnstileWidget.current ?? undefined);
    }
  }

  function rateLimitMessage(err: ApiError): string | null {
    if (err.retryAfter === null) return null;
    setResendIn(Math.ceil(err.retryAfter));
    return (
      "Too many requests. Try again in " + formatMMSS(err.retryAfter) + "."
    );
  }

  function emailRateLimitMessage(err: ApiError): string | null {
    if (err.retryAfter === null) return null;
    const seconds = Math.ceil(err.retryAfter);
    setEmailRetryIn(seconds);
    if (emailRetryTimer.current !== null) {
      window.clearInterval(emailRetryTimer.current);
    }
    emailRetryTimer.current = window.setInterval(() => {
      setEmailRetryIn((prev) => {
        if (prev > 1) return prev - 1;
        if (emailRetryTimer.current !== null) {
          window.clearInterval(emailRetryTimer.current);
          emailRetryTimer.current = null;
        }
        return 0;
      });
    }, 1000);
    return "Too many requests. Try again in " + formatMMSS(seconds) + ".";
  }

  async function submitEmail(event: FormEvent) {
    event.preventDefault();
    const trimmed = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
      setError("Enter a full email address.");
      return;
    }
    if (siteKey && !turnstileToken) {
      setError("Complete the verification check first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const sent = await requestBillSigninCode(trimmed, turnstileToken);
      setEmail(trimmed);
      setCode("");
      setOtpError(false);
      setExpired(false);
      setResendIn(sent.resend_in_s || 30);
      setStep("code");
      resetTurnstile();
    } catch (err) {
      resetTurnstile();
      setError(
        err instanceof ApiError
          ? (emailRateLimitMessage(err) ?? err.message)
          : "Couldn't send a code right now. Try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function submitCode(rawCode: string) {
    const clean = digitsOnly(rawCode);
    if (clean.length < CODE_LENGTH) {
      setError("Enter all 6 digits.");
      setOtpError(true);
      return;
    }
    setBusy(true);
    setError(null);
    setOtpError(false);
    setExpired(false);
    try {
      await verifyBillSigninCode(email, clean);
      window.location.assign("/");
    } catch (err) {
      setOtpError(true);
      if (err instanceof ApiError && err.code === "code_expired") {
        setExpired(true);
        setError("This code expired. Send a new one.");
      } else {
        setError(
          err instanceof ApiError
            ? err.message
            : "That code didn't work. Try again.",
        );
      }
      otpRef.current?.focus();
    } finally {
      setBusy(false);
    }
  }

  async function handleResend() {
    if (siteKey && !turnstileToken) {
      setError("Finish the check above first.");
      return;
    }
    setBusy(true);
    setError(null);
    setExpired(false);
    setOtpError(false);
    setCode("");
    try {
      const sent = await requestBillSigninCode(email, turnstileToken);
      setResendIn(sent.resend_in_s || 30);
      otpRef.current?.focus();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (rateLimitMessage(err) ?? err.message)
          : "Couldn't resend code. Try again.",
      );
    } finally {
      resetTurnstile();
      setBusy(false);
    }
  }

  function handleCodeChange(raw: string) {
    let next = digitsOnly(raw);
    if (otpError) {
      const rawDigits = raw.normalize("NFKC").replace(/\D/g, "");
      next =
        rawDigits.length > code.length && rawDigits.startsWith(code)
          ? rawDigits.slice(code.length, code.length + CODE_LENGTH)
          : digitsOnly(raw);
      setOtpError(false);
      setExpired(false);
      setError(null);
    }
    setCode(next);
    if (next.length === CODE_LENGTH && !busy) {
      void submitCode(next);
    }
  }

  return (
    <div className="auth-page">
      <header className="auth-top">
        <span className="auth-brand">
          <span className="mark">
            <img src="/icon-192.png" alt="" />
          </span>
          <span>
            <strong>bill</strong>.wuchuan.xyz
          </span>
        </span>
      </header>
      <main className="auth-main">
        <div className="auth-col">
          {step === "code" ? (
            <button
              type="button"
              className="auth-back"
              onClick={() => {
                setStep("email");
                setError(null);
                setOtpError(false);
                setExpired(false);
                setCode("");
              }}
            >
              ‹ Change email
            </button>
          ) : null}
          <p className="auth-eyebrow">Bill · Sign in</p>
          {step === "email" ? (
            <>
              <h1 className="auth-title">Sign in</h1>
              <p className="auth-sub">
                We&apos;ll email you a 6-digit code. No password.
              </p>
              <form
                className="auth-form"
                noValidate
                onSubmit={(e) => {
                  void submitEmail(e);
                }}
              >
                <div className="auth-field">
                  <label className="auth-label" htmlFor="bill-signin-email">
                    Email
                  </label>
                  <input
                    ref={emailRef}
                    id="bill-signin-email"
                    className="auth-input"
                    type="email"
                    autoComplete="email"
                    inputMode="email"
                    placeholder="you@example.com"
                    value={email}
                    aria-invalid={error !== null ? "true" : "false"}
                    aria-describedby={
                      error !== null ? "bill-signin-email-error" : undefined
                    }
                    onChange={(e) => {
                      setEmail(e.target.value);
                      if (error) setError(null);
                    }}
                  />
                </div>
                <div
                  ref={attachTurnstileSlot}
                  className="auth-turnstile-slot"
                />
                {error !== null ? (
                  <p
                    className="auth-error"
                    role="alert"
                    id="bill-signin-email-error"
                  >
                    {error}
                  </p>
                ) : null}
                <button
                  type="submit"
                  className="auth-submit"
                  disabled={busy || emailRetryIn > 0}
                >
                  {busy
                    ? "Sending…"
                    : emailRetryIn > 0
                      ? "Try again in " + formatMMSS(emailRetryIn)
                      : "Send code"}
                </button>
                <p className="auth-footnote">
                  Invite-only. No invite? Ask the person who runs this site.
                </p>
              </form>
            </>
          ) : (
            <>
              <h1 className="auth-title">
                {narrow ? "Enter your code" : "Check your email"}
              </h1>
              <p className="auth-sub">
                {narrow ? (
                  <>
                    Sent to <strong>{email}</strong>. Expires in 5 minutes.
                  </>
                ) : (
                  <>
                    If <strong>{email}</strong> has an invite, a 6-digit code is
                    on its way. It expires in 5 minutes.
                  </>
                )}
              </p>
              <form
                className="auth-form"
                noValidate
                onSubmit={(e) => {
                  e.preventDefault();
                  void submitCode(code);
                }}
              >
                <div className="auth-field">
                  <label className="auth-label" htmlFor="bill-signin-otp">
                    6-digit code
                  </label>
                  <div className="auth-otp-wrap">
                    {[0, 1, 2].map((i) => (
                      <span
                        key={i}
                        aria-hidden="true"
                        className={
                          "auth-otp-box" +
                          (code.length === i ? " active" : "") +
                          (otpError ? " error" : "")
                        }
                      >
                        {code[i] ?? ""}
                      </span>
                    ))}
                    <span className="auth-otp-dash" aria-hidden="true">
                      –
                    </span>
                    {[3, 4, 5].map((i) => (
                      <span
                        key={i}
                        aria-hidden="true"
                        className={
                          "auth-otp-box" +
                          (Math.min(code.length, 5) === i && code.length >= 3
                            ? " active"
                            : "") +
                          (otpError ? " error" : "")
                        }
                      >
                        {code[i] ?? ""}
                      </span>
                    ))}
                    <input
                      ref={otpRef}
                      id="bill-signin-otp"
                      className="auth-otp-input"
                      type="text"
                      inputMode="numeric"
                      pattern="[0-9]*"
                      autoComplete="one-time-code"
                      aria-describedby={
                        error !== null ? "bill-signin-code-error" : undefined
                      }
                      aria-label="6-digit code"
                      aria-invalid={otpError ? "true" : "false"}
                      maxLength={otpError ? CODE_LENGTH + 1 : CODE_LENGTH}
                      value={code}
                      readOnly={busy}
                      onChange={(e) => handleCodeChange(e.target.value)}
                      onPaste={(e) => {
                        e.preventDefault();
                        handleCodeChange(e.clipboardData.getData("text") ?? "");
                      }}
                    />
                  </div>
                </div>
                <div
                  ref={attachTurnstileSlot}
                  className="auth-turnstile-slot"
                />
                {error !== null ? (
                  <p
                    className="auth-error"
                    role="alert"
                    id="bill-signin-code-error"
                  >
                    {error}
                  </p>
                ) : null}
                {expired ? (
                  <button
                    type="button"
                    className="auth-submit"
                    disabled={busy || resendIn > 0}
                    onClick={() => {
                      void handleResend();
                    }}
                  >
                    {busy ? "Sending…" : "Send a new code"}
                  </button>
                ) : (
                  <button
                    type="submit"
                    className="auth-submit"
                    disabled={busy || code.length < CODE_LENGTH}
                  >
                    {busy ? "Verifying…" : "Verify"}
                  </button>
                )}
                <div className="auth-resend">
                  {resendIn > 0 ? (
                    <span>Resend code in {formatMMSS(resendIn)}</span>
                  ) : (
                    <button
                      type="button"
                      className="auth-link-btn"
                      disabled={busy}
                      onClick={() => {
                        void handleResend();
                      }}
                    >
                      Resend code
                    </button>
                  )}
                </div>
                <p className="auth-hint">
                  Paste the whole code and we&apos;ll fill every box.
                </p>
              </form>
            </>
          )}
          {siteKey && turnstileSlot
            ? createPortal(
                <div
                  ref={turnstileRef}
                  className="auth-turnstile"
                  data-testid="turnstile-widget"
                />,
                turnstileSlot,
              )
            : null}
        </div>
      </main>
      <footer className="auth-footer">
        Home-hosted · best effort, no SLA ·{" "}
        <a href={appsShellUrl.replace(/\/+$/, "") + "/privacy"}>Privacy</a>
      </footer>
    </div>
  );
}
