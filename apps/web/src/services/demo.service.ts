// ADR-0101: the browser's side of demo (PAPER) trading. Amounts stay strings end to end.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type DemoWallet = components['schemas']['WalletOut']
export type DemoWalletDetail = components['schemas']['WalletDetail']
export type DemoOrder = components['schemas']['OrderOut']
export type DemoQuote = components['schemas']['QuoteOut']
export type DemoOrderBody = components['schemas']['OrderCreate']

const POLL_MS = 1000

function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (!result.data) throw new ApiRequestError(normalizeApiError(result.error))
  return result.data
}

export function useDemoWallets() {
  return useQuery({
    queryKey: ['demo', 'wallets'],
    queryFn: async () => unwrap(await api.GET('/api/v1/demo/wallets')).wallets,
  })
}

export function useDemoWallet(walletId: string | null) {
  return useQuery({
    queryKey: ['demo', 'wallet', walletId],
    enabled: walletId !== null,
    refetchInterval: POLL_MS,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/demo/wallets/{wallet_id}', {
          params: { path: { wallet_id: walletId as string } },
        }),
      ),
  })
}

export function useDemoQuote(instrumentId: string | null) {
  return useQuery({
    queryKey: ['demo', 'quote', instrumentId],
    enabled: instrumentId !== null,
    refetchInterval: POLL_MS,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/demo/quotes/{instrument_id}', {
          params: { path: { instrument_id: instrumentId as string } },
        }),
      ),
  })
}

function useRefresh() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: ['demo'] })
}

export function useCreateDemoWallet() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: { name: string; balance: string }) =>
      unwrap(await api.POST('/api/v1/demo/wallets', { body })),
    onSuccess: refresh,
  })
}

export function useSetDemoLimits(walletId: string) {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: {
      leverage: number
      max_order_value: string
      max_daily_loss: string
    }) =>
      unwrap(
        await api.PUT('/api/v1/demo/wallets/{wallet_id}/limits', {
          params: { path: { wallet_id: walletId } },
          body,
        }),
      ),
    onSuccess: refresh,
  })
}

export function useHaltDemoWallet(walletId: string) {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (halted: boolean) =>
      unwrap(
        await api.PUT('/api/v1/demo/wallets/{wallet_id}/halt', {
          params: { path: { wallet_id: walletId } },
          body: { halted },
        }),
      ),
    onSuccess: refresh,
  })
}

export function usePlaceDemoOrder(walletId: string) {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: DemoOrderBody) =>
      unwrap(
        await api.POST('/api/v1/demo/wallets/{wallet_id}/orders', {
          params: { path: { wallet_id: walletId } },
          body,
        }),
      ),
    onSuccess: refresh,
  })
}

export function useCancelDemoOrder() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (orderId: string) =>
      unwrap(
        await api.POST('/api/v1/demo/orders/{order_id}/cancel', {
          params: { path: { order_id: orderId } },
        }),
      ),
    onSuccess: refresh,
  })
}

// Wallet tabs: rename, reorder, archive and restore. Nothing is ever deleted.
export function useArchivedDemoWallets() {
  return useQuery({
    queryKey: ['demo', 'wallets', 'archived'],
    queryFn: async () => unwrap(await api.GET('/api/v1/demo/wallets/archived')).wallets,
  })
}

export function useRenameDemoWallet() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (v: { walletId: string; name: string }) =>
      unwrap(
        await api.PATCH('/api/v1/demo/wallets/{wallet_id}', {
          params: { path: { wallet_id: v.walletId } },
          body: { name: v.name },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useArchiveDemoWallet() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (walletId: string) =>
      unwrap(
        await api.POST('/api/v1/demo/wallets/{wallet_id}/archive', {
          params: { path: { wallet_id: walletId } },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useRestoreDemoWallet() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (walletId: string) =>
      unwrap(
        await api.POST('/api/v1/demo/wallets/{wallet_id}/restore', {
          params: { path: { wallet_id: walletId } },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useReorderDemoWallets() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (walletIds: string[]) =>
      unwrap(await api.POST('/api/v1/demo/wallets/reorder', { body: { wallet_ids: walletIds } })),
    onSuccess: refresh,
  })
}
