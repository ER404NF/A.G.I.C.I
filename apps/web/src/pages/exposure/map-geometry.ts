// The offline map's arithmetic (ADR-0105). Longitudes are squeezed by the cosine of the middle
// latitude, so distances look right near the event. No tiles, no request: the outline is bundled.
import type { Exposure, ExposureShapes } from '../../services/exposure.service'
import outline from './us-map.json'

export interface Frame {
  west: number
  south: number
  east: number
  north: number
}

export const WIDTH = 900
export const HEIGHT = 520
export const UNITED_STATES: Frame = { west: -126, south: 23, east: -65, north: 50 }

export type Project = (lon: number, lat: number) => [number, number]

function shapeFrame(shapes: ExposureShapes): Frame | null {
  let west = Infinity
  let south = Infinity
  let east = -Infinity
  let north = -Infinity
  const add = (lon: number, lat: number): void => {
    west = Math.min(west, lon)
    east = Math.max(east, lon)
    south = Math.min(south, lat)
    north = Math.max(north, lat)
  }
  for (const band of shapes.bands)
    for (const [w = 0, s = 0, e = 0, n = 0] of band.boxes) {
      add(w, s)
      add(e, n)
    }
  for (const area of shapes.areas)
    for (const ring of area.rings) for (const [lon = 0, lat = 0] of ring) add(lon, lat)
  return Number.isFinite(west) ? { west, south, east, north } : null
}

// What to show first: the affected area with some room, at least about 150 km across.
export function frameFor(shapes: ExposureShapes | undefined, view: Exposure): Frame {
  let frame = shapes ? shapeFrame(shapes) : null
  if (!frame && view.latitude !== null && view.longitude !== null)
    frame = {
      west: view.longitude,
      east: view.longitude,
      south: view.latitude,
      north: view.latitude,
    }
  if (!frame) return UNITED_STATES
  const roomLon = Math.max((frame.east - frame.west) * 0.12, 0.8)
  const roomLat = Math.max((frame.north - frame.south) * 0.12, 0.6)
  return {
    west: frame.west - roomLon,
    east: frame.east + roomLon,
    south: frame.south - roomLat,
    north: frame.north + roomLat,
  }
}

export function zoomed(frame: Frame, factor: number): Frame {
  const lon = (frame.west + frame.east) / 2
  const lat = (frame.south + frame.north) / 2
  const halfLon = Math.min(Math.max(((frame.east - frame.west) / 2) * factor, 0.1), 90)
  const halfLat = Math.min(Math.max(((frame.north - frame.south) / 2) * factor, 0.08), 45)
  return { west: lon - halfLon, east: lon + halfLon, south: lat - halfLat, north: lat + halfLat }
}

export function moved(frame: Frame, right: number, up: number): Frame {
  const lon = (frame.east - frame.west) * right
  const lat = (frame.north - frame.south) * up
  return {
    west: frame.west + lon,
    east: frame.east + lon,
    south: frame.south + lat,
    north: frame.north + lat,
  }
}

export function projection(frame: Frame): Project {
  const lon0 = (frame.west + frame.east) / 2
  const lat0 = (frame.south + frame.north) / 2
  const squeeze = Math.cos((lat0 * Math.PI) / 180)
  const scale = Math.min(
    WIDTH / ((frame.east - frame.west) * squeeze),
    HEIGHT / (frame.north - frame.south),
  )
  return (lon, lat) => [
    WIDTH / 2 + (lon - lon0) * squeeze * scale,
    HEIGHT / 2 - (lat - lat0) * scale,
  ]
}

const at = ([x, y]: [number, number]): string => `${x.toFixed(1)} ${y.toFixed(1)}`

export function boxesPath(boxes: number[][], project: Project): string {
  return boxes
    .map(([w = 0, s = 0, e = 0, n = 0]) => {
      const [x0, y0] = project(w, n)
      const [x1, y1] = project(e, s)
      // A hair of overlap, or thin seams show between neighbouring boxes.
      return `M${at([x0, y0])}H${(x1 + 0.3).toFixed(1)}V${(y1 + 0.3).toFixed(1)}H${x0.toFixed(1)}Z`
    })
    .join('')
}

export function ringsPath(rings: number[][][], project: Project): string {
  return rings
    .map((ring) => `M${ring.map(([lon = 0, lat = 0]) => at(project(lon, lat))).join('L')}Z`)
    .join('')
}

// Outline rings are stored as whole numbers, each point as the step from the one before it.
function unpack(flat: number[]): number[][] {
  const points: number[][] = []
  let lon = 0
  let lat = 0
  for (let i = 0; i + 1 < flat.length; i += 2) {
    lon += flat[i] ?? 0
    lat += flat[i + 1] ?? 0
    points.push([lon / outline.scale, lat / outline.scale])
  }
  return points
}

export const LAND: number[][][] = outline.land.map(unpack)
export const STATES = outline.states.map(({ code, rings }) => {
  const shapes = rings.map(unpack)
  const biggest = shapes.reduce((a, b) => (b.length > a.length ? b : a), shapes[0] ?? [])
  const lons = biggest.map(([lon = 0]) => lon)
  const lats = biggest.map(([, lat = 0]) => lat)
  return {
    code,
    rings: shapes,
    label: [
      (Math.min(...lons) + Math.max(...lons)) / 2,
      (Math.min(...lats) + Math.max(...lats)) / 2,
    ] as const,
  }
})
