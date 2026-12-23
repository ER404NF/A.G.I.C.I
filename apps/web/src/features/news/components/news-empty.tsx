import { Newspaper } from 'lucide-react'
import { useSyncExternalStore, type JSX } from 'react'
import { Link } from 'react-router'
import { EmptyState } from '../../../components/ui/empty-state'
import { ROUTES } from '../../../router/routes'
import { useNewsSources, type NewsSource } from '../../../services/news.service'

export type NewsWait = 'off' | 'offline' | 'failing' | 'collecting' | 'unknown'

/** Why there is no news yet, from what the collector recorded for each feed. */
// eslint-disable-next-line react-refresh/only-export-components
export function newsWait(sources: NewsSource[] | undefined, online: boolean): NewsWait {
  if (!online) return 'offline'
  if (sources === undefined) return 'unknown'
  const feeds = sources.filter((source) => source.enabled).flatMap((source) => source.feeds)
  if (feeds.length === 0) return 'off'
  // one feed that can still answer is enough reason to wait
  return feeds.every((feed) => feed.consecutive_failures > 0) ? 'failing' : 'collecting'
}

const TEXT: Record<NewsWait, { title: string; description: string }> = {
  off: {
    title: 'No news source is switched on',
    description: 'Nothing is being collected on this computer.',
  },
  offline: {
    title: 'This computer is offline',
    description: 'News is collected when the internet connection is back.',
  },
  failing: {
    title: 'The news sources did not answer',
    description:
      'Check your internet connection. The app keeps trying by itself, so you do not have to do anything else.',
  },
  collecting: {
    title: 'News is being collected',
    description:
      'The installed app reads the central bank feeds by itself. The first headlines can take a few minutes to appear here.',
  },
  unknown: { title: 'No news yet', description: 'Headlines appear here when they are collected.' },
}

function subscribe(changed: () => void): () => void {
  window.addEventListener('online', changed)
  window.addEventListener('offline', changed)
  return () => {
    window.removeEventListener('online', changed)
    window.removeEventListener('offline', changed)
  }
}

export function NewsEmpty(): JSX.Element {
  const sources = useNewsSources()
  const online = useSyncExternalStore(subscribe, () => navigator.onLine)
  const text = TEXT[newsWait(sources.data?.sources, online)]
  return (
    <EmptyState
      icon={<Newspaper aria-hidden="true" className="h-10 w-10" />}
      title={text.title}
      description={text.description}
      secondaryAction={
        <Link
          to={ROUTES.app}
          className="tp-target inline-flex items-center text-tp-accent underline"
        >
          Search markets meanwhile
        </Link>
      }
    />
  )
}
