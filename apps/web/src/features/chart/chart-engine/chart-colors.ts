// The chart draws on a canvas and cannot read CSS variables itself, so they are resolved once.
import { FALLBACK_COLORS, type ChartColors } from './lwc-controller'

function cssColor(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  return styles.getPropertyValue(name).trim() || fallback
}

export function resolveChartColors(element: Element): ChartColors {
  const styles = getComputedStyle(element)
  return {
    background: cssColor(styles, '--color-panel-bg', FALLBACK_COLORS.background),
    text: cssColor(styles, '--color-text-secondary', FALLBACK_COLORS.text),
    grid: cssColor(styles, '--color-border', FALLBACK_COLORS.grid),
    up: cssColor(styles, '--color-positive', FALLBACK_COLORS.up),
    down: cssColor(styles, '--color-negative', FALLBACK_COLORS.down),
    volume: cssColor(styles, '--color-text-muted', FALLBACK_COLORS.volume),
    palette: [
      cssColor(styles, '--color-accent', FALLBACK_COLORS.palette[0]!),
      cssColor(styles, '--color-warning', FALLBACK_COLORS.palette[1]!),
      FALLBACK_COLORS.palette[2]!,
      FALLBACK_COLORS.palette[3]!,
      cssColor(styles, '--color-text-secondary', FALLBACK_COLORS.palette[4]!),
    ],
  }
}
