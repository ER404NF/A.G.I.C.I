// Human labels and a display grouping for the canonical metrics. The server owns the dictionary
// (`fundamentals/normalization/mappings.py`) and does not publish it, so these labels live here;
// a metric the client does not know yet still shows, under "Other", with its id humanized.

export interface MetricInfo {
  label: string
  group: string
}

export const GROUP_ORDER = [
  'Income statement',
  'Balance sheet',
  'Cash flow',
  'Per share and shares',
  'Other',
] as const

const INFO: Record<string, MetricInfo> = {
  revenue: { label: 'Revenue', group: 'Income statement' },
  cost_of_revenue: { label: 'Cost of revenue', group: 'Income statement' },
  gross_profit: { label: 'Gross profit', group: 'Income statement' },
  operating_income: { label: 'Operating income', group: 'Income statement' },
  net_income: { label: 'Net income', group: 'Income statement' },
  cash_and_equivalents: { label: 'Cash and equivalents', group: 'Balance sheet' },
  accounts_receivable: { label: 'Accounts receivable', group: 'Balance sheet' },
  inventory: { label: 'Inventory', group: 'Balance sheet' },
  current_assets: { label: 'Current assets', group: 'Balance sheet' },
  total_assets: { label: 'Total assets', group: 'Balance sheet' },
  current_liabilities: { label: 'Current liabilities', group: 'Balance sheet' },
  total_liabilities: { label: 'Total liabilities', group: 'Balance sheet' },
  stockholders_equity: { label: "Stockholders' equity", group: 'Balance sheet' },
  operating_cash_flow: { label: 'Operating cash flow', group: 'Cash flow' },
  capital_expenditures: { label: 'Capital expenditures', group: 'Cash flow' },
  free_cash_flow_derived: { label: 'Free cash flow (derived)', group: 'Cash flow' },
  basic_eps: { label: 'Basic EPS', group: 'Per share and shares' },
  diluted_eps: { label: 'Diluted EPS', group: 'Per share and shares' },
  shares_outstanding: { label: 'Shares outstanding', group: 'Per share and shares' },
  weighted_average_diluted_shares: {
    label: 'Diluted shares (weighted average)',
    group: 'Per share and shares',
  },
}

const ORDER = Object.keys(INFO)

// Position in the dictionary, so rows keep a financial-statement order, not an alphabetical one.
export function metricRank(metric: string): number {
  const index = ORDER.indexOf(metric)
  return index === -1 ? ORDER.length : index
}

function humanize(metric: string): string {
  const spaced = metric.replaceAll('_', ' ')
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

export function metricInfo(metric: string): MetricInfo {
  // a trailing-twelve-month result is named `ttm_<metric>` by the server
  const base = metric.startsWith('ttm_') ? metric.slice(4) : metric
  const known = INFO[base]
  if (known) return metric === base ? known : { ...known, label: `${known.label} (TTM)` }
  return { label: humanize(metric), group: 'Other' }
}
