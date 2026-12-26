const TURNSTILE_SCRIPT_URL =
  "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const SERVICE_WORKER_URL = "/sw.js";

type TrustedScriptURL = string & { readonly __brand: "TrustedScriptURL" };

type TrustedTypePolicy = {
  createScriptURL(input: string): TrustedScriptURL;
};

type TrustedTypePolicyFactory = {
  createPolicy(
    name: string,
    rules: { createScriptURL(input: string): string },
  ): TrustedTypePolicy;
};

function getTrustedTypes(): TrustedTypePolicyFactory | undefined {
  return (window as unknown as { trustedTypes?: TrustedTypePolicyFactory })
    .trustedTypes;
}

let turnstilePolicy: TrustedTypePolicy | null | undefined;
let swPolicy: TrustedTypePolicy | null | undefined;

export function trustedTurnstileScriptUrl(): string {
  if (turnstilePolicy === undefined) {
    const tt = getTrustedTypes();
    turnstilePolicy = tt
      ? tt.createPolicy("billzebub-turnstile", {
          createScriptURL(input: string) {
            if (input !== TURNSTILE_SCRIPT_URL) {
              throw new TypeError("Unexpected Turnstile script URL");
            }
            return input;
          },
        })
      : null;
  }
  return (turnstilePolicy
    ? turnstilePolicy.createScriptURL(TURNSTILE_SCRIPT_URL)
    : TURNSTILE_SCRIPT_URL) as unknown as string;
}

export function trustedServiceWorkerUrl(): string {
  if (swPolicy === undefined) {
    const tt = getTrustedTypes();
    swPolicy = tt
      ? tt.createPolicy("billzebub-sw", {
          createScriptURL(input: string) {
            if (input !== SERVICE_WORKER_URL) {
              throw new TypeError("Unexpected service worker URL");
            }
            return input;
          },
        })
      : null;
  }
  return (swPolicy
    ? swPolicy.createScriptURL(SERVICE_WORKER_URL)
    : SERVICE_WORKER_URL) as unknown as string;
}
