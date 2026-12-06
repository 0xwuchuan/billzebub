import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const tokens = readFileSync("src/styles/tokens.css", "utf8");
const html = readFileSync("index.html", "utf8");
const manifest = JSON.parse(
  readFileSync("public/site.webmanifest", "utf8"),
) as { theme_color: string; background_color: string };
const value = (name: string) =>
  tokens.match(new RegExp(`--bz-${name}:\\s*([^;]+)`))?.[1];

describe("dark-only token contract", () => {
  it("uses one root palette and dark browser controls", () => {
    expect(tokens.match(/:root/g)).toHaveLength(1);
    expect(tokens.match(/color-scheme:\s*\w+/g)).toEqual([
      "color-scheme: dark",
    ]);
    expect(tokens).not.toMatch(/\[.*?\]/);
    expect(html).toContain('<meta name="color-scheme" content="dark"');
  });
  it("matches browser and installed app chrome to the canvas", () => {
    const metas = [
      ...html.matchAll(/<meta\s+name="theme-color"\s+content="([^"]+)"\s*\/>/g),
    ];
    expect(html.match(/name="theme-color"/g)).toHaveLength(1);
    expect(metas).toHaveLength(1);
    expect(value("bg")).toBe("#0a0a0a");
    expect(metas[0]?.[1]).toBe(value("bg"));
    expect(manifest.theme_color).toBe(value("bg"));
    expect(manifest.background_color).toBe(value("bg"));
    expect(html).toContain('name="apple-mobile-web-app-status-bar-style"');
    expect(html).toContain('content="black-translucent"');
  });
  it("keeps status and cyan separate from all twelve category hues", () => {
    const hues = [...tokens.matchAll(/--bz-hue-[\w-]+:\s*(#[\da-f]{6})/g)].map(
      (match) => match[1],
    );
    expect(hues).toHaveLength(12);
    for (const role of [
      "income",
      "danger",
      "provisional",
      "warning",
      "success",
    ]) {
      for (const suffix of ["", "-solid"]) {
        expect(value(role + suffix)).toMatch(/^#[\da-f]{6}$/);
        expect(hues).not.toContain(value(role + suffix));
      }
    }
    expect(hues).not.toContain(value("accent"));
    expect(tokens).not.toContain("--bz-hue-cyan");
  });
  it("keeps every status colour at least ΔE 14 (CIE76) from every category hue", () => {
    const hues = [...tokens.matchAll(/--bz-hue-[\w-]+:\s*(#[\da-f]{6})/g)].map(
      (match) => match[1] ?? "",
    );
    expect(hues).toHaveLength(12);
    const failures: string[] = [];
    for (const role of [
      "income",
      "danger",
      "provisional",
      "warning",
      "success",
    ]) {
      for (const suffix of ["", "-solid"]) {
        const status = value(role + suffix) ?? "";
        for (const hue of hues) {
          const distance = deltaE76(status, hue);
          if (distance < 14) {
            failures.push(`${role}${suffix} ${status} vs ${hue}: ${distance}`);
          }
        }
      }
    }
    expect(failures).toEqual([]);
  });
  it("measures ΔE on the CIE Lab scale", () => {
    expect(deltaE76("#000000", "#ffffff")).toBeCloseTo(100, 0);
    expect(deltaE76("#3fb868", "#3fb868")).toBe(0);
  });
  it("keeps the type and geometry contracts", () => {
    expect(value("font")).toContain("Geist Variable");
    expect(value("mono")).toContain("Geist Mono Variable");
    expect(value("nums")).toBe("tabular-nums");
    expect(value("radius-card")).toBe("8px");
    expect(value("control-h")).toBe("2.25rem");
    expect(value("space-1")).toBe("4px");
  });
});

function deltaE76(a: string, b: string): number {
  const [l1, a1, b1] = lab(a);
  const [l2, a2, b2] = lab(b);
  return Math.hypot(l1 - l2, a1 - a2, b1 - b2);
}

function lab(hex: string): [number, number, number] {
  const channel = (offset: number) => {
    const c = parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const [r, g, b] = [channel(1), channel(3), channel(5)];
  const x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047;
  const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  const z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883;
  const f = (t: number) =>
    t > 216 / 24389 ? Math.cbrt(t) : (841 / 108) * t + 4 / 29;
  return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
}
