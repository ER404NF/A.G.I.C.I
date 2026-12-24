import { useMemo, useState, type JSX } from 'react'
import { Minus, MoveDown, MoveLeft, MoveRight, MoveUp, Plus } from 'lucide-react'
import { Button } from '../../components/ui/button'
import type { Exposure, ExposureShapes, ExposureSite } from '../../services/exposure.service'
import {
  boxesPath,
  frameFor,
  HEIGHT,
  LAND,
  moved,
  projection,
  ringsPath,
  STATES,
  WIDTH,
  zoomed,
  type Frame,
} from './map-geometry'
import { valueText } from './wording'

const strength = (value: number): number => Math.min(0.14 + (value - 4) * 0.13, 0.75)

// A picture of what the table below it says; the table is the accessible version. Sites linked to
// a holding are diamonds, others are dots, so the difference does not rest on colour.
export function ExposureMap({
  view,
  shapes,
  sites,
}: {
  view: Exposure
  shapes: ExposureShapes | undefined
  sites: ExposureSite[]
}): JSX.Element {
  const start = useMemo(() => frameFor(shapes, view), [shapes, view])
  const [chosen, setChosen] = useState<Frame | null>(null)
  const frame = chosen ?? start
  const project = useMemo(() => projection(frame), [frame])
  const background = useMemo(
    () => ({
      land: ringsPath(LAND, project),
      states: STATES.map((s) => ringsPath(s.rings, project)),
    }),
    [project],
  )
  const area = useMemo(
    () => ({
      bands: (shapes?.bands ?? []).map((b) => ({ value: b.value, d: boxesPath(b.boxes, project) })),
      areas: (shapes?.areas ?? []).map((a) => ({ value: a.value, d: ringsPath(a.rings, project) })),
    }),
    [shapes, project],
  )
  const held = sites.filter((site) => site.holding_ids.length > 0)
  const others = sites.filter((site) => site.holding_ids.length === 0)
  const centre =
    view.kind !== 'WEATHER_ALERT' && view.latitude !== null && view.longitude !== null
      ? project(view.longitude, view.latitude)
      : null
  const title = (site: ExposureSite): string =>
    `${site.name}: ${valueText(view.kind, site.value)}, ${site.owners.map((o) => o.name).join('; ') || 'no owner listed'}`

  return (
    <figure className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Move the map">
        <Button aria-label="Zoom in" onClick={() => setChosen(zoomed(frame, 0.6))}>
          <Plus aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button aria-label="Zoom out" onClick={() => setChosen(zoomed(frame, 1.7))}>
          <Minus aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button aria-label="Move west" onClick={() => setChosen(moved(frame, -0.25, 0))}>
          <MoveLeft aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button aria-label="Move east" onClick={() => setChosen(moved(frame, 0.25, 0))}>
          <MoveRight aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button aria-label="Move north" onClick={() => setChosen(moved(frame, 0, 0.25))}>
          <MoveUp aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button aria-label="Move south" onClick={() => setChosen(moved(frame, 0, -0.25))}>
          <MoveDown aria-hidden="true" className="h-4 w-4" />
        </Button>
        <Button disabled={chosen === null} onClick={() => setChosen(null)}>
          Back to the event
        </Button>
      </div>
      <svg
        data-plain
        role="img"
        aria-label={`Map of ${view.title} with ${sites.length} affected sites. The table below lists the same sites.`}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="w-full rounded-tp-md border border-tp-line bg-tp-app"
      >
        <path d={background.land} className="fill-tp-panel stroke-tp-line" />
        {background.states.map((d, i) => (
          <path key={STATES[i]?.code} d={d} className="fill-tp-surface stroke-tp-line-strong" />
        ))}
        {area.bands.map((band) => (
          <path
            key={band.value}
            d={band.d}
            className="fill-tp-warning"
            fillOpacity={strength(band.value)}
          />
        ))}
        {area.areas.map((shape, i) => (
          <path
            key={i}
            d={shape.d}
            fillRule="evenodd"
            className="fill-tp-warning stroke-tp-warning"
            fillOpacity={0.22}
          />
        ))}
        {STATES.map(({ code, label }) => {
          const [x, y] = project(label[0], label[1])
          return x > 10 && x < WIDTH - 10 && y > 10 && y < HEIGHT - 10 ? (
            <text key={code} x={x} y={y} textAnchor="middle" className="fill-tp-muted text-sm">
              {code}
            </text>
          ) : null
        })}
        {centre && (
          <path
            d={`M${centre[0] - 9} ${centre[1]}h18M${centre[0]} ${centre[1] - 9}v18`}
            className="stroke-tp-danger"
            strokeWidth={3}
          />
        )}
        {others.map((site) => {
          const [x, y] = project(site.longitude, site.latitude)
          return (
            <circle
              key={site.facility_id}
              cx={x}
              cy={y}
              r={4}
              className="fill-tp-text stroke-tp-panel"
            >
              <title>{title(site)}</title>
            </circle>
          )
        })}
        {held.map((site) => {
          const [x, y] = project(site.longitude, site.latitude)
          return (
            <path
              key={site.facility_id}
              d={`M${x} ${y - 11}l11 11l-11 11l-11 -11z`}
              className="fill-tp-accent stroke-tp-text"
              strokeWidth={2}
            >
              <title>{title(site)}</title>
            </path>
          )
        })}
      </svg>
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-tp-text-2">
        <span>◆ Your holdings</span>
        <span>● Other sites</span>
        {centre && <span>✚ {view.kind === 'STORM' ? 'Storm centre' : 'Epicentre'}</span>}
        {area.bands.map((band) => (
          <span key={band.value} className="inline-flex items-center gap-1">
            <svg aria-hidden="true" width="14" height="14" className="border border-tp-line">
              <rect
                width="14"
                height="14"
                className="fill-tp-warning"
                fillOpacity={strength(band.value)}
              />
            </svg>
            Shaking {band.value}
          </span>
        ))}
        {area.areas.some((a) => a.value !== null) && (
          <span>Shaded: winds of 34, 50 and 64 knots</span>
        )}
        <span>Outlines: Natural Earth. The map is stored in the app and loads nothing.</span>
      </figcaption>
    </figure>
  )
}
