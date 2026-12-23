import { describe, expect, it } from 'vitest'
import { HEIGHT, LAND, projection, STATES, UNITED_STATES, WIDTH, zoomed } from './map-geometry'

describe('the offline map', () => {
  it('has every state and unpacks them to real places', () => {
    expect(STATES).toHaveLength(51)
    const texas = STATES.find((state) => state.code === 'TX')!
    const [lon, lat] = texas.label
    expect(lon).toBeGreaterThan(-102)
    expect(lon).toBeLessThan(-98)
    expect(lat).toBeGreaterThan(30)
    expect(lat).toBeLessThan(33)
    expect(LAND.length).toBeGreaterThan(100)
  })

  it('puts north up, east right and the middle in the middle', () => {
    const project = projection(UNITED_STATES)
    const [x, y] = project(-95.5, 36.5)
    expect(x).toBeCloseTo(WIDTH / 2)
    expect(y).toBeCloseTo(HEIGHT / 2)
    expect(project(-90, 36.5)[0]).toBeGreaterThan(x)
    expect(project(-95.5, 40)[1]).toBeLessThan(y)
    const closer = projection(zoomed(UNITED_STATES, 0.5))
    expect(closer(-90, 36.5)[0] - x).toBeCloseTo((project(-90, 36.5)[0] - x) * 2)
  })
})
