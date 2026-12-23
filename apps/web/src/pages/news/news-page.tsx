import type { JSX } from 'react'
import { Tabs } from 'radix-ui'
import { EventsFeed } from '../../features/events/components/events-feed'
import { MacroReleases } from '../../features/news/components/macro-releases'
import { NewsFeed } from '../../features/news/components/news-feed'
import { ScheduledEvents } from '../../features/news/components/scheduled-events'
import { StorageSetting } from '../../features/news/components/storage-setting'
import { SourcesPanel } from '../../features/news/components/sources-panel'
import { usePageTitle } from '../../hooks/use-page-title'

// M2.34 / M2.120: one <h1> per page. M9.26: headlines come from sources the collector has read; each
// shows who published it, when it claims to have been published, and when this app first saw it.
// Nothing is ever invented, and an empty feed says why it is empty.
export function NewsPage(): JSX.Element {
  usePageTitle('News')
  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">News</h1>
      <Tabs.Root defaultValue="feed" className="flex flex-col gap-4">
        <Tabs.List aria-label="News views" className="flex flex-wrap gap-1">
          {[
            ['feed', 'Headlines'],
            ['events', 'Events'],
            ['scheduled', 'Scheduled'],
            ['macro', 'Macro'],
            ['sources', 'Sources'],
            ['storage', 'Storage'],
          ].map(([value, label]) => (
            <Tabs.Trigger
              key={value}
              value={value ?? ''}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 text-sm text-tp-text data-[state=active]:border-tp-accent data-[state=active]:font-semibold"
            >
              {label}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <Tabs.Content value="feed">
          <NewsFeed />
        </Tabs.Content>
        <Tabs.Content value="events">
          <EventsFeed />
        </Tabs.Content>
        <Tabs.Content value="scheduled">
          <ScheduledEvents />
        </Tabs.Content>
        <Tabs.Content value="macro">
          <MacroReleases />
        </Tabs.Content>
        <Tabs.Content value="sources">
          <SourcesPanel />
        </Tabs.Content>
        <Tabs.Content value="storage">
          <StorageSetting />
        </Tabs.Content>
      </Tabs.Root>
    </div>
  )
}
