import { useState, type FormEvent, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { formatInstant } from '../../lib/format-time'
import {
  errorText,
  useAskEarthquake,
  useAskYear,
  useCheckNow,
  useSwitch,
  type ExposureStatus,
} from '../../services/exposure.service'
import { Panel, Problem } from './panel'

const REQUEST_STATES: Record<string, string> = {
  WAITING: 'Waiting',
  RUNNING: 'Downloading',
  DONE: 'Done',
  FAILED: 'Failed',
}

export function TurnOn(): JSX.Element {
  const change = useSwitch()
  return (
    <Panel title="This is off">
      <p className="text-sm text-tp-text-2">
        When you turn it on, this computer downloads public records from four US government
        services: EPA (large industrial and energy sites), USGS (earthquakes), the National Weather
        Service (weather alerts) and the National Hurricane Center (storms).
      </p>
      <ul className="ml-5 list-disc text-sm text-tp-text-2">
        <li>
          Your holdings and matches stay on this computer. The downloads are the same whether you
          have holdings or not.
        </li>
        <li>
          Those services see this computer’s internet address, as any website you open does. Nothing
          else about you is sent.
        </li>
        <li>
          The first download can be around 300 MB and take several minutes. After that, only new
          records are downloaded while the app is open.
        </li>
      </ul>
      <Problem text={change.error ? errorText(change.error) : null} />
      <div>
        <Button variant="primary" disabled={change.isPending} onClick={() => change.mutate(true)}>
          Turn on physical exposure
        </Button>
      </div>
    </Panel>
  )
}

export function SourcesPanel({ status }: { status: ExposureStatus }): JSX.Element {
  const turnOff = useSwitch()
  const checkNow = useCheckNow()
  const quake = useAskEarthquake()
  const year = useAskYear()
  const [quakeId, setQuakeId] = useState('')
  const [yearText, setYearText] = useState('')
  const failed = turnOff.error ?? checkNow.error

  function askQuake(event: FormEvent): void {
    event.preventDefault()
    quake.mutate(quakeId.trim(), { onSuccess: () => setQuakeId('') })
  }

  function askYear(event: FormEvent): void {
    event.preventDefault()
    year.mutate(Number(yearText), { onSuccess: () => setYearText('') })
  }

  return (
    <Panel title="Sources">
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Sources table">
        <table className="w-full text-left text-sm text-tp-text">
          <thead>
            <tr className="text-tp-text-2">
              <th scope="col" className="py-1 pr-3 font-semibold">
                Source
              </th>
              <th scope="col" className="py-1 pr-3 font-semibold">
                Last good answer
              </th>
              <th scope="col" className="py-1 font-semibold">
                State
              </th>
            </tr>
          </thead>
          <tbody>
            {status.sources.map((source) => (
              <tr key={source.source_id} className="border-t border-tp-line align-top">
                <th scope="row" className="py-2 pr-3 font-normal">
                  {source.name}
                </th>
                <td className="py-2 pr-3">
                  {source.last_success_at ? formatInstant(source.last_success_at) : 'None yet'}
                </td>
                <td className="py-2">
                  {source.running
                    ? 'Downloading now'
                    : source.last_error
                      ? `Problem: ${source.last_error}`
                      : source.stale
                        ? 'Late: what is shown may be out of date'
                        : source.last_success_at
                          ? 'Up to date'
                          : 'Waiting'}
                  {source.zone_only_alerts
                    ? `. ${source.zone_only_alerts} alerts name only forecast zones and are not shown.`
                    : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-sm text-tp-text-2">
        EPA years saved here:{' '}
        {status.facility_years.length === 0
          ? 'none yet'
          : status.facility_years
              .map((y) => `${y.year} (${y.sites.toLocaleString('en-US')} sites)`)
              .join(', ')}
        . EPA publishes about a year or more behind.
      </p>
      {!status.collecting && (
        <p className="text-sm text-tp-warning">This server is not collecting exposure data.</p>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <form onSubmit={askQuake} className="flex flex-col gap-2">
          <Field
            id="exposure-quake"
            label="Add a past earthquake"
            hint="Its USGS event ID, for example ci38457511. USGS sees which one you ask for."
          >
            <Input
              id="exposure-quake"
              aria-describedby="exposure-quake-hint"
              autoComplete="off"
              value={quakeId}
              onChange={(event) => setQuakeId(event.target.value)}
            />
          </Field>
          <Problem text={quake.error ? errorText(quake.error) : null} />
          <div>
            <Button type="submit" disabled={quakeId.trim() === '' || quake.isPending}>
              Download earthquake
            </Button>
          </div>
        </form>
        <form onSubmit={askYear} className="flex flex-col gap-2">
          <Field
            id="exposure-year"
            label="Add an EPA year"
            hint="From 2010. Use the year of the event you are looking at."
          >
            <Input
              id="exposure-year"
              aria-describedby="exposure-year-hint"
              inputMode="numeric"
              autoComplete="off"
              value={yearText}
              onChange={(event) => setYearText(event.target.value)}
            />
          </Field>
          <Problem text={year.error ? errorText(year.error) : null} />
          <div>
            <Button type="submit" disabled={!/^\d{4}$/.test(yearText.trim()) || year.isPending}>
              Download year
            </Button>
          </div>
        </form>
      </div>
      {status.requests.length > 0 && (
        <ul aria-label="Downloads you asked for" className="flex flex-col gap-1 text-sm">
          {status.requests.map((request) => (
            <li key={request.request_id} className="text-tp-text-2">
              <span className="font-semibold text-tp-text">
                {request.kind === 'EARTHQUAKE' ? 'Earthquake' : 'EPA year'} {request.what}
              </span>
              : {REQUEST_STATES[request.state] ?? request.state}
              {request.message ? `. ${request.message}` : ''}
            </li>
          ))}
        </ul>
      )}
      <Problem text={failed ? errorText(failed) : null} />
      <div className="flex flex-wrap gap-2">
        <Button disabled={checkNow.isPending} onClick={() => checkNow.mutate()}>
          Check for new events now
        </Button>
        <Button disabled={turnOff.isPending} onClick={() => turnOff.mutate(false)}>
          Turn off
        </Button>
      </div>
    </Panel>
  )
}
