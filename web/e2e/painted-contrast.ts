import type { Locator } from "@playwright/test";

export type Paint = { fill: string; label: string; ratio: number };

/**
 * What a control actually paints: pixels are grouped into 3-bit buckets, and a
 * bucket is represented by its most common exact colour (so an antialiased
 * rounded-corner pixel never stands in for the fill). The commonest bucket is
 * the fill and the most distant well-populated bucket is the label. Resolved
 * CSS colours miss opacity, filters and blending, so this reads the screenshot.
 */
export async function paintedPaint(control: Locator): Promise<Paint> {
  const png = await control.screenshot();
  return control.page().evaluate(async (b64) => {
    const image = new Image();
    image.src = `data:image/png;base64,${b64}`;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const ctx = canvas.getContext("2d");
    if (ctx === null) {
      throw new Error("no canvas");
    }
    ctx.drawImage(image, 0, 0);
    const { data } = ctx.getImageData(0, 0, image.width, image.height);
    const toLinear = (channel: number) => {
      const c = channel / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    };
    const luminance = (r: number, g: number, b: number) =>
      0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
    const buckets = new Map<
      string,
      {
        n: number;
        colours: Map<string, { n: number; r: number; g: number; b: number }>;
      }
    >();
    for (let i = 0; i < data.length; i += 4) {
      const r = data[i] ?? 0;
      const g = data[i + 1] ?? 0;
      const b = data[i + 2] ?? 0;
      const key = `${r >> 3},${g >> 3},${b >> 3}`;
      const bucket = buckets.get(key) ?? { n: 0, colours: new Map() };
      bucket.n += 1;
      const exact = `${r},${g},${b}`;
      const colour = bucket.colours.get(exact);
      if (colour === undefined) {
        bucket.colours.set(exact, { n: 1, r, g, b });
      } else {
        colour.n += 1;
      }
      buckets.set(key, bucket);
    }
    const modes = [...buckets.values()].map((bucket) => {
      const mode = [...bucket.colours.values()].sort((a, b) => b.n - a.n)[0];
      if (mode === undefined) {
        throw new Error("empty bucket");
      }
      return {
        n: bucket.n,
        r: mode.r,
        g: mode.g,
        b: mode.b,
        l: luminance(mode.r, mode.g, mode.b),
      };
    });
    const ranked = modes.sort((a, b) => b.n - a.n);
    const fill = ranked[0];
    if (fill === undefined) {
      throw new Error("empty screenshot");
    }
    const label = ranked
      .filter((item) => item.n >= 20 && Math.abs(item.l - fill.l) > 0.02)
      .sort((a, b) => Math.abs(b.l - fill.l) - Math.abs(a.l - fill.l))[0];
    if (label === undefined) {
      throw new Error("no label pixels");
    }
    const hex = (c: { r: number; g: number; b: number }) =>
      `#${[c.r, c.g, c.b].map((n) => n.toString(16).padStart(2, "0")).join("")}`;
    return {
      fill: hex(fill),
      label: hex(label),
      ratio:
        (Math.max(fill.l, label.l) + 0.05) / (Math.min(fill.l, label.l) + 0.05),
    };
  }, png.toString("base64"));
}

export async function paintedContrast(control: Locator): Promise<number> {
  return (await paintedPaint(control)).ratio;
}
