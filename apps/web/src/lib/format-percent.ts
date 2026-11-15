// A change as a signed percentage with two decimals: 0.0123 -> "+1.23%", -0.05 -> "-5.00%". A change too
// small to show at two decimals reads "0.00%" without a sign, never "-0.00%" or "+0.00%".
export function formatPercent(fraction: number): string {
  const percent = fraction * 100
  const text = Math.abs(percent) < 0.005 ? '0.00' : percent.toFixed(2)
  return `${percent > 0 && text !== '0.00' ? '+' : ''}${text}%`
}
