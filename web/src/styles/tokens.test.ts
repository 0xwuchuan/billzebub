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
  it("keeps the type and geometry contracts", () => {
    expect(value("font")).toContain("Geist Variable");
    expect(value("mono")).toContain("Geist Mono Variable");
    expect(value("nums")).toBe("tabular-nums");
    expect(value("radius-card")).toBe("8px");
    expect(value("control-h")).toBe("2.25rem");
    expect(value("space-1")).toBe("4px");
  });
});
