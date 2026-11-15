// M6.130-M6.133: a chart's indicators stay current from the SAME market-data socket the candles use.
// The server calculates each new value from the bars it publishes; this hook only subscribes the
// chart's visible instances, puts each update into the calculation the chart already holds, and
// fetches that calculation again whenever the server says it cannot be extended (an older bar
// changed, the stored bars were rebuilt, the browser fell behind) or the socket was away.
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { getMarketSocket } from '../../../api/use-market-socket'
import type { IndicatorMessage, LiveIndicatorInstance } from '../../../api/market-socket'
import type { IndicatorCalculation } from '../../../services/indicators.service'
import { applyIndicatorUpdate } from '../chart-engine/indicator-live'

export interface LiveIndicatorsOptions {
  enabled: boolean
  instrumentId: string
  timeframe: string
  sessionPolicy: string
  instances: readonly LiveIndicatorInstance[]
  // the query key of the calculation the updates are merged into
  calculationKey: readonly unknown[]
}

export interface NotLive {
  instanceId: string
  reason: string
}

const CALCULATION_PREFIX = ['indicators', 'calculate'] as const

export function useLiveIndicators(options: LiveIndicatorsOptions): { notLive: NotLive[] } {
  const queryClient = useQueryClient()
  const chartId = useId()
  const [notLive, setNotLive] = useState<NotLive[]>([])
  // bumped when the server dropped our calculation: subscribing again asks for a fresh one
  const [generation, setGeneration] = useState(0)
  const keyRef = useRef(options.calculationKey)
  useEffect(() => {
    keyRef.current = options.calculationKey
  })
  const identity = JSON.stringify([
    options.instrumentId,
    options.timeframe,
    options.sessionPolicy,
    options.instances,
  ])

  useEffect(() => {
    if (!options.enabled || options.instances.length === 0) return
    const refetch = (): void => {
      void queryClient.invalidateQueries({ queryKey: CALCULATION_PREFIX })
    }
    const listener = (message: IndicatorMessage): void => {
      switch (message.type) {
        case 'indicator_subscription_ack':
          setNotLive(message.rejected.map((r) => ({ instanceId: r.instance_id, reason: r.reason })))
          return
        case 'indicator_update':
          queryClient.setQueryData<IndicatorCalculation>(keyRef.current, (current) =>
            current === undefined ? current : applyIndicatorUpdate(current, message),
          )
          return
        case 'indicator_invalidate':
          refetch() // an older bar changed: the stored calculation is the one that is right
          return
        case 'indicator_resync':
          refetch()
          setGeneration((value) => value + 1) // the server dropped the state: subscribe again
          return
        case 'indicator_reconnected':
          refetch() // whatever was calculated while the socket was away
          return
      }
    }
    const release = getMarketSocket().subscribeIndicators(
      {
        chartId,
        instrumentId: options.instrumentId,
        timeframe: options.timeframe,
        sessionPolicy: options.sessionPolicy,
        instances: [...options.instances],
      },
      listener,
    )
    return () => {
      release()
      setNotLive([])
    }
    // `identity` stands for the instrument, timeframe, policy and instances
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options.enabled, identity, generation, chartId, queryClient])

  return { notLive }
}
