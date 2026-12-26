import { spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(THIS_DIR, "../..");
const WEB_DIST = path.join(REPO_ROOT, "web", "dist");

async function findFreePort(): Promise<number> {
  return await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      if (addr === null || typeof addr === "string") {
        server.close();
        reject(new Error("failed to pick free port"));
        return;
      }
      const port = addr.port;
      server.close(() => resolve(port));
    });
    server.on("error", reject);
  });
}

async function waitForReady(url: string, timeoutMs = 15_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

let apiProc: ChildProcess | null = null;
let apiBaseUrl = "";
let parentServer: http.Server | null = null;
let parentBaseUrl = "";

test.describe("strict CSP & Trusted Types on built SPA", () => {
  test.beforeAll(async () => {
    if (!fs.existsSync(path.join(WEB_DIST, "index.html"))) {
      throw new Error(
        `Built SPA missing at ${WEB_DIST}/index.html; run 'make build' first.`,
      );
    }
    const port = await findFreePort();
    apiBaseUrl = `http://127.0.0.1:${port}`;
    const pyScript = [
      "import uvicorn",
      "from pathlib import Path",
      "from billzebub.api import create_app",
      "from billzebub.config import Settings",
      "class FakeDB:",
      "    def ping(self): return None",
      "    def close(self): return None",
      `app = create_app(Settings(web_root=Path(${JSON.stringify(WEB_DIST)}), development_identity="owner@example.com"), FakeDB())`,
      `uvicorn.run(app, host="127.0.0.1", port=${port}, log_level="warning")`,
    ].join("\n");
    apiProc = spawn("uv", ["run", "python", "-c", pyScript], {
      cwd: REPO_ROOT,
      stdio: "pipe",
    });
    await waitForReady(`${apiBaseUrl}/health/live`);

    // Tiny helper server on a distinct origin to prove frame-ancestors 'none' blocks framing.
    const parentPort = await findFreePort();
    parentBaseUrl = `http://127.0.0.1:${parentPort}`;
    parentServer = http.createServer((_req, res) => {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(
        `<!doctype html><html><body><iframe id="target" src="${apiBaseUrl}/"></iframe></body></html>`,
      );
    });
    await new Promise<void>((resolve) =>
      parentServer?.listen(parentPort, "127.0.0.1", () => resolve()),
    );
  });

  test.afterAll(async () => {
    if (apiProc) {
      apiProc.kill("SIGTERM");
      apiProc = null;
    }
    if (parentServer) {
      await new Promise<void>((resolve) =>
        parentServer?.close(() => resolve()),
      );
      parentServer = null;
    }
  });

  test("built SPA runs cleanly under strict CSP; blocks inline script, eval, Trusted Types, framing, and Turnstile outside /signin", async ({
    page,
  }) => {
    const violations: string[] = [];
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.addInitScript(() => {
      (window as unknown as { __cspViolations: string[] }).__cspViolations = [];
      document.addEventListener("securitypolicyviolation", (event) => {
        (
          window as unknown as { __cspViolations: string[] }
        ).__cspViolations.push(
          `${event.effectiveDirective}:${event.blockedURI}`,
        );
      });
    });

    await page.route("**/api/v1/**", (route) => {
      const url = route.request().url();
      if (url.endsWith("/whoami")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ login: "owner@example.com", name: "Owner" }),
        });
      }
      if (url.endsWith("/categories")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            items: [
              {
                id: "c1",
                name: "Transport",
                slug: "transport",
                active: true,
                kind: "expense",
                parent_id: null,
                description: null,
              },
            ],
          }),
        });
      }
      if (url.endsWith("/financial-accounts")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            items: [
              {
                id: "a1",
                slug: "dbs-wwmc",
                display_name: "DBS WWMC",
                institution: "DBS",
                kind: "credit_card",
                default_currency: "SGD",
                active: true,
                wallet_aliases: [],
              },
            ],
          }),
        });
      }
      if (url.includes("/recurrings/summary")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            monthly_total: { amount: "0.00", currency: "SGD" },
            confirmed_count: 0,
            proposed_count: 0,
            upcoming: [],
          }),
        });
      }
      if (url.includes("/statement-coverage")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ months: [], accounts: [] }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], next_cursor: null }),
      });
    });

    const firstRes = await page.goto(`${apiBaseUrl}/#/transactions`);
    expect(firstRes?.status()).toBe(200);
    const firstCsp = firstRes?.headers()["content-security-policy"] ?? "";
    expect(firstCsp).toContain("require-trusted-types-for 'script'");
    expect(firstCsp).toContain("frame-ancestors 'none'");
    expect(firstCsp).toContain("base-uri 'none'");
    expect(firstCsp).not.toContain("challenges.cloudflare.com");
    expect(firstCsp).not.toContain("billzebub-turnstile");

    await expect(
      page.getByRole("button", { name: /Switch app/i }),
    ).toBeVisible();

    // Zero violations during normal SPA load
    const bootViolations = await page.evaluate(
      () =>
        (window as unknown as { __cspViolations: string[] }).__cspViolations,
    );
    expect(bootViolations).toEqual([]);
    expect(pageErrors).toEqual([]);

    // 1. Inline script is blocked by CSP (even via text node, and textContent is blocked by Trusted Types)
    const inlineResult = await page.evaluate(async () => {
      let textContentErr: string | null = null;
      const s1 = document.createElement("script");
      try {
        s1.textContent = "window.__inlineRan = true;";
      } catch (err) {
        textContentErr = err instanceof Error ? err.name : String(err);
      }
      const s2 = document.createElement("script");
      s2.appendChild(document.createTextNode("window.__inlineRan = true;"));
      document.head.appendChild(s2);
      await new Promise((r) => setTimeout(r, 50));
      return {
        textContentErr,
        ran: Boolean(
          (window as unknown as { __inlineRan?: boolean }).__inlineRan,
        ),
        violations: (window as unknown as { __cspViolations: string[] })
          .__cspViolations,
      };
    });
    expect(inlineResult.textContentErr).toBe("TypeError");
    expect(inlineResult.ran).toBe(false);
    expect(
      inlineResult.violations.some((v) =>
        /(script-src|require-trusted-types-for)/.test(v),
      ),
    ).toBe(true);

    // 2. eval() / new Function() throws under strict CSP (run outside DevTools evaluate wrapper)
    const evalError = await page.evaluate(
      () =>
        new Promise<string | null>((resolve) => {
          setTimeout(() => {
            try {
              // eslint-disable-next-line no-new-func
              new Function("return 1 + 1")();
              resolve(null);
            } catch (err) {
              resolve(err instanceof Error ? err.name : String(err));
            }
          }, 0);
        }),
    );
    expect(evalError).toBe("EvalError");

    // 3. Trusted Types blocks raw script.src and raw innerHTML, and disallows Turnstile policy on /
    const ttResult = await page.evaluate(() => {
      const out: Record<string, string | null> = {
        scriptSrc: null,
        innerHTML: null,
        turnstilePolicy: null,
      };
      try {
        const s = document.createElement("script");
        s.src = "https://evil.example/payload.js";
      } catch (err) {
        out.scriptSrc = err instanceof Error ? err.name : String(err);
      }
      try {
        const d = document.createElement("div");
        d.innerHTML = "<img src=x>";
      } catch (err) {
        out.innerHTML = err instanceof Error ? err.name : String(err);
      }
      try {
        const tt = (
          window as unknown as {
            trustedTypes?: {
              createPolicy: (n: string, r: Record<string, unknown>) => unknown;
            };
          }
        ).trustedTypes;
        tt?.createPolicy("billzebub-turnstile", {
          createScriptURL: (u: string) => u,
        });
      } catch (err) {
        out.turnstilePolicy = err instanceof Error ? err.name : String(err);
      }
      return out;
    });
    expect(ttResult.scriptSrc).toBe("TypeError");
    expect(ttResult.innerHTML).toBe("TypeError");
    expect(ttResult.turnstilePolicy).toBe("TypeError");

    // 4. Per-request nonce rotates on reload
    const secondRes = await page.goto(`${apiBaseUrl}/#/transactions`);
    const secondCsp = secondRes?.headers()["content-security-policy"] ?? "";
    expect(secondCsp).not.toBe(firstCsp);

    // 5. Iframe framing is blocked by frame-ancestors 'none'
    const frameResp = await page.goto(parentBaseUrl);
    expect(frameResp?.status()).toBe(200);
    await page.waitForTimeout(300);
    const framed = page.frameLocator("#target");
    await expect(framed.locator("#root")).toHaveCount(0);

    expect(violations).toEqual([]);
  });

  test("/signin runs cleanly with Turnstile carve-out under strict CSP + Trusted Types", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.route("https://challenges.cloudflare.com/**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/javascript",
        body: 'window.turnstile = { render: function (el, opts) { el.textContent = "Verified (Turnstile)"; if (opts && opts.callback) opts.callback("tok-csp"); return "w1"; }, reset: function () {}, remove: function () {} };',
      }),
    );
    await page.route("**/api/auth/config", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          platform_auth_enabled: true,
          turnstile_site_key: "test-site-key",
          apps_shell_url: "https://apps.wuchuan.xyz",
          tailscale_header_auth_enabled: true,
        }),
      }),
    );
    await page.addInitScript(() => {
      (window as unknown as { __cspViolations: string[] }).__cspViolations = [];
      document.addEventListener("securitypolicyviolation", (event) => {
        (
          window as unknown as { __cspViolations: string[] }
        ).__cspViolations.push(
          `${event.effectiveDirective}:${event.blockedURI}`,
        );
      });
    });

    const res = await page.goto(`${apiBaseUrl}/signin`);
    expect(res?.status()).toBe(200);
    const csp = res?.headers()["content-security-policy"] ?? "";
    expect(csp).toContain("https://challenges.cloudflare.com");
    expect(csp).toContain("trusted-types billzebub-turnstile");
    expect(csp).toContain("require-trusted-types-for 'script'");
    expect(csp).toContain("frame-ancestors 'none'");

    await expect(page.getByText("Bill · Sign in")).toBeVisible();
    await expect(page.getByText("Verified (Turnstile)")).toBeVisible();

    const bootViolations = await page.evaluate(
      () =>
        (window as unknown as { __cspViolations: string[] }).__cspViolations,
    );
    expect(bootViolations).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
