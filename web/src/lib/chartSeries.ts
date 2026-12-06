import type { DitherSeries } from "../components/dither-kit/DitherCharts";

export const CONFIRMATION_SERIES: DitherSeries[] = [
  {
    key: "confirmed",
    label: "Confirmed",
    color: "var(--bz-chart-1)",
    variant: "soft",
  },
  {
    key: "provisional",
    label: "Provisional",
    color: "var(--bz-chart-provisional)",
    variant: "soft",
  },
];
