import { type FormEvent, type JSX, useState } from 'react'
import type { AiConversationSummary } from '../../services/ai-conversations.service'

// The conversation selector of the assistant panel (M10.48): switch between the user's stored
// conversations, start a new one, rename or delete the open one. Deleting archives it (nothing is
// destroyed) and asks first. All the work is done by the panel; this only asks for it.

interface ConversationBarProps {
  conversations: readonly AiConversationSummary[]
  activeId: string | null
  busy: boolean
  failure: string | null
  onSelect: (id: string | null) => void
  // each answers whether it worked; on failure the panel says why and the form stays open
  onRename: (id: string, title: string) => Promise<boolean>
  onDelete: (id: string) => Promise<boolean>
}

const NEW_CONVERSATION = ''

export function ConversationBar({
  conversations,
  activeId,
  busy,
  failure,
  onSelect,
  onRename,
  onDelete,
}: ConversationBarProps): JSX.Element {
  const [mode, setMode] = useState<'idle' | 'renaming' | 'deleting'>('idle')
  const [title, setTitle] = useState('')
  const active = conversations.find((c) => c.conversation_id === activeId) ?? null

  const startRename = () => {
    setTitle(active?.title ?? '')
    setMode('renaming')
  }
  const saveRename = async (event: FormEvent) => {
    event.preventDefault()
    if (activeId === null || title.trim() === '') return
    if (await onRename(activeId, title.trim())) setMode('idle')
  }
  const confirmDelete = async () => {
    if (activeId === null) return
    if (await onDelete(activeId)) setMode('idle')
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="ai-conversation" className="sr-only">
          Conversation
        </label>
        <select
          id="ai-conversation"
          value={activeId ?? NEW_CONVERSATION}
          disabled={busy}
          onChange={(event) => {
            setMode('idle')
            onSelect(event.target.value === NEW_CONVERSATION ? null : event.target.value)
          }}
          className="tp-target min-w-0 flex-1 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
        >
          <option value={NEW_CONVERSATION}>New conversation</option>
          {conversations.map((c) => (
            <option key={c.conversation_id} value={c.conversation_id}>
              {c.title}
            </option>
          ))}
        </select>
        {active && mode === 'idle' && (
          <>
            <button
              type="button"
              onClick={startRename}
              disabled={busy}
              className="tp-target rounded-tp-md px-2 text-sm text-tp-text-2 hover:bg-tp-surface disabled:opacity-50"
            >
              Rename
            </button>
            <button
              type="button"
              onClick={() => setMode('deleting')}
              disabled={busy}
              className="tp-target rounded-tp-md px-2 text-sm text-tp-text-2 hover:bg-tp-surface disabled:opacity-50"
            >
              Delete
            </button>
          </>
        )}
      </div>
      {active && mode === 'renaming' && (
        <form onSubmit={(event) => void saveRename(event)} className="flex flex-wrap gap-2">
          <label htmlFor="ai-conversation-title" className="sr-only">
            Conversation title
          </label>
          <input
            id="ai-conversation-title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={120}
            className="tp-target min-w-0 flex-1 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          />
          <button
            type="submit"
            disabled={title.trim() === ''}
            className="tp-target rounded-tp-md bg-tp-accent px-3 text-sm font-semibold text-tp-on-accent disabled:opacity-50"
          >
            Save title
          </button>
          <button
            type="button"
            onClick={() => setMode('idle')}
            className="tp-target rounded-tp-md px-2 text-sm text-tp-text-2 hover:bg-tp-surface"
          >
            Cancel
          </button>
        </form>
      )}
      {active && mode === 'deleting' && (
        <div role="group" aria-label="Delete this conversation?" className="flex flex-wrap gap-2">
          <span className="self-center text-sm text-tp-text-2">
            Remove &ldquo;{active.title}&rdquo; from your list?
          </span>
          <button
            type="button"
            onClick={() => void confirmDelete()}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm font-semibold text-tp-text"
          >
            Delete conversation
          </button>
          <button
            type="button"
            onClick={() => setMode('idle')}
            className="tp-target rounded-tp-md px-2 text-sm text-tp-text-2 hover:bg-tp-surface"
          >
            Keep it
          </button>
        </div>
      )}
      {failure && (
        <p role="alert" className="text-sm text-tp-text">
          {failure}
        </p>
      )}
    </div>
  )
}
