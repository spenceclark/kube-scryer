# KubeScryer style guide

Source image: [assets/style-guide.png](../assets/style-guide.png). Tokens: [design/tokens.css](../design/tokens.css) and [design/tokens.json](../design/tokens.json).

## Logos

| File | Use |
|---|---|
| [assets/logo.png](../assets/logo.png) | Full logo with wordmark: README, about screens, large empty states |
| [assets/logo-mark.png](../assets/logo-mark.png) | Compact mark on a transparent background: favicon, app header, sidebar, small spaces |

## Colour palette

| Name | Hex | Use |
|---|---|---|
| Midnight | `#081633` | App background, base dark surface |
| Indigo | `#2B2E83` | Raised surfaces, selected rows, secondary accents |
| Azure | `#2F7BF6` | Primary accent: buttons, links, focus, first chart series |
| Cyan Glow | `#72E8FF` | Highlights and active or streaming states; second chart series |
| Mist | `#EEF4FF` | Primary text on dark |
| Slate | `#5B6480` | Muted text, borders, inactive elements |
| Success | `#2BCB84` | Healthy / ready |
| Warning | `#F5B942` | Degraded / pending |
| Danger | `#F25F5C` | Failed / unavailable / errors |

## Typography

| Role | Font |
|---|---|
| Headings | Sora Semibold (600) |
| UI and body | Inter |
| Code and data in answers (resource names, quantities, YAML) | JetBrains Mono |

App controls and lists use Inter, even when they show a cluster or namespace name.

| Size | Token | Use |
|---|---|---|
| 12px | `--ks-text-xs` | Ages, tags, captions |
| 14px | `--ks-text-sm` | Lists, controls, tables |
| 16px | `--ks-text-md` | Answers |
| 18px | `--ks-text-lg` | Titles |

## Style notes

- Dark surfaces with luminous accents.
- Rounded panels and subtle borders.
- High information density, calm visual hierarchy.
- Charts use blue and cyan as primary colours; warm colours (warning, danger) only for alerts.
- Use glow sparingly, only for active or streaming states.
