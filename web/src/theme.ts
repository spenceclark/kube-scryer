import { defaultDarkTheme, type ThemeProps } from "@openuidev/react-ui";

/** The KubeScryer palette (design/tokens.css) mapped onto OpenUI's theme tokens. Dark only. */
const mix = (color: string, percent: number, other = "transparent") =>
  `color-mix(in srgb, ${color} ${percent}%, ${other})`;

const mist = "#eef4ff";
const azure = "#2f7bf6";
// OpenUI picks from the middle: one series gets the fourth colour, two get the third and fifth, and
// more spread out from there. So azure and cyan sit around the middle, and slate comes last.
const series = ["#5b6480", "#a9c8ff", azure, "#2b9fc4", "#72e8ff", "#6d70d8"];

/**
 * OpenUI writes its font families into every text style. Swap each for the brand font in
 * design/tokens.css, so that one definition decides the fonts of the whole app.
 */
const fonts = Object.fromEntries(
  Object.entries(defaultDarkTheme).flatMap(([token, value]) => {
    if (typeof value !== "string") return [];
    const role = /^(font|text)Heading/.test(token) ? "heading" : "body";
    const branded = value
      .replace('"Inter", sans-serif', `var(--ks-font-${role})`)
      .replace('"SFMono-Regular", Menlo, monospace', "var(--ks-font-mono)");
    return branded === value ? [] : [[token, branded]];
  }),
);

export const theme: ThemeProps = {
  mode: "dark",
  darkTheme: {
    ...fonts,
    background: "#081633",
    foreground: mix("#081633", 92, mist),
    popoverBackground: mix("#081633", 86, mist),
    sunkLight: mix("#000000", 10),
    sunk: mix("#000000", 18),
    sunkDeep: mix("#000000", 28),
    elevatedLight: mix(mist, 4),
    elevated: mix(mist, 8),
    elevatedStrong: mix(mist, 14),
    highlightSubtle: mix(azure, 8),
    highlight: mix(azure, 14),
    highlightStrong: mix(azure, 22),
    textNeutralPrimary: mist,
    textNeutralSecondary: mix(mist, 68),
    textNeutralTertiary: mix(mist, 42),
    textNeutralLink: "#72e8ff",
    textBrand: "#72e8ff",
    textAccentPrimary: "#ffffff",
    textSuccessPrimary: "#2bcb84",
    textAlertPrimary: "#f5b942",
    textDangerPrimary: "#f25f5c",
    textInfoPrimary: "#72e8ff",
    infoBackground: mix(azure, 16),
    successBackground: mix("#2bcb84", 14),
    alertBackground: mix("#f5b942", 14),
    dangerBackground: mix("#f25f5c", 14),
    interactiveAccentDefault: azure,
    interactiveAccentHover: mix(azure, 84, "#ffffff"),
    interactiveAccentPressed: mix(azure, 84, "#000000"),
    interactiveAccentDisabled: mix(azure, 40),
    borderDefault: mix(azure, 22),
    borderInteractive: mix(azure, 34),
    borderInteractiveEmphasis: mix(azure, 60),
    borderInteractiveSelected: "#72e8ff",
    borderAccent: mix(azure, 34),
    invertedBackground: "#a9c8ff",
    chatUserResponseBg: "#2b2e83",
    chatUserResponseText: mist,
    defaultChartPalette: series,
    barChartPalette: series,
    lineChartPalette: series,
    areaChartPalette: series,
    pieChartPalette: series,
    radarChartPalette: series,
    radialChartPalette: series,
    horizontalBarChartPalette: series,
  },
};
