import type { Locator } from "@playwright/test";

/**
 * Contrast of what a control actually paints: the commonest pixel colour is the
 * fill and the most distant well-populated colour is the label. Resolved CSS
 * colours miss opacity, filters and blending, so this reads the screenshot.
 */
export async function paintedContrast(control: Locator): Promise<number> {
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
    const buckets = new Map<string, { n: number; l: number }>();
    for (let i = 0; i < data.length; i += 4) {
      const r = data[i] ?? 0;
      const g = data[i + 1] ?? 0;
      const b = data[i + 2] ?? 0;
      const key = `${r >> 3},${g >> 3},${b >> 3}`;
      const bucket = buckets.get(key);
      if (bucket === undefined) {
        buckets.set(key, { n: 1, l: luminance(r, g, b) });
      } else {
        bucket.n += 1;
      }
    }
    const ranked = [...buckets.values()].sort((a, b) => b.n - a.n);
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
    return (
      (Math.max(fill.l, label.l) + 0.05) / (Math.min(fill.l, label.l) + 0.05)
    );
  }, png.toString("base64"));
}
