// M2.83: every TanStack Query key lives here. Components never hand-type a
// key string.
export const queryKeys = {
  session: ['session'] as const,
  // M10: whether the assistant has a model configured
  aiStatus: ['ai', 'status'] as const,
  // M10.43: the user's stored conversations (private: dropped on sign-out)
  aiConversations: ['ai', 'conversations'] as const,
  capabilities: ['meta', 'capabilities'] as const,
  instrumentMasterSources: ['instrument-master', 'sources'] as const,
  homeSavedSummary: ['home', 'saved-summary'] as const,
  instrumentSearch: (query: string) => ['instruments', 'search', query] as const,
  instrument: (id: string) => ['instruments', 'detail', id] as const,
  watchlists: ['watchlists'] as const,
  archivedWatchlists: ['watchlists', 'archived'] as const,
  watchlist: (id: string) => ['watchlists', id] as const,
  // M7.53-M7.54: every view is instrument-bound; layout/chart identity narrows non-global scopes.
  drawings: (instrumentId: string, layoutId: string | null, chartSlotId: string | null) =>
    ['drawings', instrumentId, layoutId, chartSlotId] as const,
  // M8: filings and fundamentals belong to one issuer
  fundamentals: (issuerId: string, period: string) => ['fundamentals', issuerId, period] as const,
  filing: (filingId: string) => ['fundamentals', 'filing', filingId] as const,
  filings: (issuerId: string, form: string, amendments: string, limit: number) =>
    ['fundamentals', issuerId, 'filings', form, amendments, limit] as const,
  events: (issuerId: string, limit: number) => ['fundamentals', issuerId, 'events', limit] as const,
  filingDiff: (current: string, previous: string, mode: string) =>
    ['fundamentals', 'diff', current, previous, mode] as const,
  // M9: the news feed is keyed by its filters; one item and the source list have their own keys
  news: (filters: object) => ['news', 'feed', filters] as const,
  venues: ['venues'] as const,
  newsItem: (newsId: string) => ['news', 'item', newsId] as const,
  newsSources: ['news', 'sources'] as const,
  newsLatency: ['news', 'latency'] as const,
  // M9: an instrument's events (the page of a feed, never an offset)
  instrumentEvents: (instrumentId: string) => ['events', 'instrument', instrumentId] as const,
  eventsFeed: (eventType: string) => ['events', 'feed', eventType] as const,
  chartEvents: (instrumentId: string) => ['events', 'chart', instrumentId] as const,
  // M9.24: how an instrument's price moved after an event, by the bars measured on
  eventOutcomes: (eventId: string, instrumentId: string, timeframeSeconds: number) =>
    ['event-outcomes', eventId, instrumentId, timeframeSeconds] as const,
  // M9.22: the calendar of scheduled events, by how far back it looks
  scheduledEvents: (scope: string, cancelled: boolean) =>
    ['scheduled-events', scope, cancelled] as const,
  // M9.23: the series that have macro values, and the releases of one series
  macroSeries: ['macro', 'series'] as const,
  macroReleases: (seriesKey: string) => ['macro', 'releases', seriesKey] as const,
  systemInfo: ['system-info'] as const,
  firstRun: ['first-run'] as const,
  setupCheck: ['meta', 'setup'] as const,
  setupKeys: ['meta', 'setup-keys'] as const,
  restartNeeded: ['meta', 'restart-needed'] as const,
  welcomePair: ['instruments', 'welcome-pair'] as const,
  job: (jobId: string | null) => ['job', jobId] as const,
  // M5.119 (05-B9): dated reference values (ECB), apart from prices
  referenceSeries: ['market-data', 'reference', 'series'] as const,
  referenceObservations: (seriesId: string) =>
    ['market-data', 'reference', 'observations', seriesId] as const,
  // M5.52 (05-B5): the freshness of the newest value and the limits of each source
  marketLatest: (instrumentId: string) => ['market-data', 'latest', instrumentId] as const,
  marketSources: ['market-data', 'sources'] as const,
  marketBars: (
    instrumentId: string,
    timeframeSeconds: number,
    start: string,
    end: string,
    sessionPolicy: string,
  ) => ['market-data', 'bars', instrumentId, timeframeSeconds, start, end, sessionPolicy] as const,
}

// Query data that belongs to the signed-in user. On sign-out or a confirmed
// 401 these are dropped (M2.8 / M2.110) so no protected data outlives the
// session in memory.
export const PRIVATE_QUERY_ROOTS = [
  'ai',
  'meta',
  'home',
  'job',
  'instruments',
  'watchlists',
  'demo',
  'traders',
  'exposure',
  'agent',
  'indicators',
  'sections',
  'market-notes',
  'market-data',
  'drawings',
  'fundamentals',
  'news',
  'events',
  'scheduled-events',
  'event-outcomes',
  'macro',
] as const
