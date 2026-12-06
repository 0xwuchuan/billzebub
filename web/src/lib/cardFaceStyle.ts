import type { CSSProperties } from "react";

import type { CardColour } from "./cardDue";

export function cardFaceVars(
  colour: Exclude<CardColour, "auto">,
): CSSProperties {
  return {
    ["--card-face-fill" as string]: `var(--bz-card-face-${colour})`,
    ["--card-face-border" as string]: `var(--bz-card-face-${colour}-border)`,
  };
}
