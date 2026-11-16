// What a citation's source type is called, and where its card is on the page (M10.36).

const TYPE_LABELS: Record<string, string> = {
  market_bars: 'Price bars',
  indicator: 'Indicator',
  chart: 'Chart',
  workspace: 'Chart',
  instrument: 'Instrument',
  drawing: 'Drawing',
  fundamental: 'Company figure',
  derived_fundamental: 'Derived figure',
  filing: 'Filing',
  news_event: 'News event',
  news_item: 'News item',
  scheduled_event: 'Scheduled event',
}

export function sourceTypeLabel(type: string): string {
  return TYPE_LABELS[type] ?? 'Source'
}

export function citationAnchor(turnId: string, number: number): string {
  return `${turnId}-source-${number}`
}
