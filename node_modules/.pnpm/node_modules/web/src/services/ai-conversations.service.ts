import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// The user's stored conversations with the assistant (M10.43-M10.47). Every call is the signed-in
// user's own; another user's conversation is a 404 like a missing one, and deleting archives.

export type AiConversationSummary = components['schemas']['ConversationOut']
export type AiConversationDetail = components['schemas']['ConversationDetailOut']
export type AiStoredMessage = components['schemas']['MessageOut']

export function useAiConversations(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.aiConversations,
    queryFn: async (): Promise<AiConversationSummary[]> => {
      const { data, error } = await api.GET('/api/v1/ai/conversations')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.conversations
    },
    enabled,
    staleTime: 15_000,
    retry: false,
  })
}

export async function fetchAiConversation(id: string): Promise<AiConversationDetail> {
  const { data, error } = await api.GET('/api/v1/ai/conversations/{conversation_id}', {
    params: { path: { conversation_id: id } },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

export async function createAiConversation(): Promise<AiConversationSummary> {
  const { data, error } = await api.POST('/api/v1/ai/conversations', {
    body: { scope: 'GLOBAL' },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

export async function renameAiConversation(
  id: string,
  title: string,
): Promise<AiConversationSummary> {
  const { data, error } = await api.PATCH('/api/v1/ai/conversations/{conversation_id}', {
    params: { path: { conversation_id: id } },
    body: { title },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

/** Archives: the conversation leaves the list; nothing is destroyed. */
export async function archiveAiConversation(id: string): Promise<void> {
  const { response, error } = await api.DELETE('/api/v1/ai/conversations/{conversation_id}', {
    params: { path: { conversation_id: id } },
  })
  if (!response.ok) throw new ApiRequestError(normalizeApiError(error))
}
