import { useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import {
  type FormEvent,
  type JSX,
  type KeyboardEvent,
  type ReactNode,
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
} from 'react'
import { Dialog } from 'radix-ui'
import { Link } from 'react-router'
import { ApiRequestError } from '../../api/client'
import { queryKeys } from '../../api/query-keys'
import { useShell } from '../../app/shell/shell-context'
import {
  getActiveAiConversation,
  setActiveAiConversation,
  useActiveAiConversation,
} from '../../features/ai/active-conversation'
import { getActiveRun, setActiveRun } from '../../features/ai/active-run'
import { type AiChartContext, useAiChartContext } from '../../features/ai/chart-context'
import { turnsFromMessages } from '../../features/ai/stored-turns'
import { suggestedPrompts } from '../../features/ai/suggested-prompts'
import { useConversation } from '../../features/ai/use-conversation'
import {
  archiveAiConversation,
  createAiConversation,
  fetchAiConversation,
  renameAiConversation,
  useAiConversations,
} from '../../services/ai-conversations.service'
import { ROUTES } from '../../router/routes'
import { useAiStatus } from '../../services/ai.service'
import { AiTurnView } from './ai-turn-view'
import { ConversationBar } from './conversation-bar'

// M10.48: what the assistant's panel says and does, whether it is shown as a modal dialog (compact
// screens) or docked beside the page (desktop). What it says about itself is what the server says:
// with no model configured it says the assistant is not connected and offers nothing to type into,
// and only a configured one gets the conversation. It never claims a connection it has not seen.

const MAX_QUESTION = 8000

// A description line is a Dialog.Description inside the modal (it names the dialog for assistive
// technology) and a plain paragraph inside the docked panel, which is not a dialog.
const InsideDialog = createContext(true)
export const DockedPanel = ({ children }: { children: ReactNode }): JSX.Element => (
  <InsideDialog.Provider value={false}>{children}</InsideDialog.Provider>
)

function Description({
  className,
  children,
}: {
  className: string
  children: ReactNode
}): JSX.Element {
  return useContext(InsideDialog) ? (
    <Dialog.Description className={className}>{children}</Dialog.Description>
  ) : (
    <p className={className}>{children}</p>
  )
}

function chartClaim(chart: AiChartContext) {
  return {
    instrument_id: chart.instrumentId,
    timeframe_seconds: chart.timeframeSeconds,
    visible_from: chart.visibleFrom,
    visible_to: chart.visibleTo,
    session_mode: chart.sessionMode,
    scale_mode: chart.scaleMode,
  }
}

/** The part of the panel under its title: the conversation, or the plain statement that the
 *  assistant is not connected (or that this is still being checked). */
export function AiPanelBody(): JSX.Element {
  // asked for as soon as the shell exists, so the answer is there by the time anyone opens the panel
  const status = useAiStatus(true)
  const { dispatch } = useShell()
  if (status.data?.configured === true) return <Conversation />
  if (status.isPending) {
    return (
      <Description className="mt-3 text-tp-text-2">
        Checking whether the assistant is connected…
      </Description>
    )
  }
  return (
    <>
      <Description className="mt-3 text-tp-text-2">AI research is not connected yet.</Description>
      <p className="mt-2 text-tp-text-2">
        {status.isError
          ? 'The app could not check the connection. Close this panel and open it again.'
          : 'With your own NVIDIA key you can ask questions about your charts, news and company figures. It is optional: everything else works without it.'}
      </p>
      {!status.isError && (
        <p className="mt-2">
          <Link
            to={ROUTES.settingsSetup}
            onClick={() => dispatch({ type: 'ai/close' })}
            className="font-semibold text-tp-accent underline"
          >
            Open the setup check
          </Link>
        </p>
      )}
    </>
  )
}

function reason(error: unknown): string {
  return error instanceof ApiRequestError ? error.shape.message : 'Something went wrong. Try again.'
}

function Conversation(): JSX.Element {
  const conversation = useConversation()
  const { load, resume } = conversation
  const queryClient = useQueryClient()
  const activeId = useActiveAiConversation()
  const stored = useAiConversations(true)
  const [barFailure, setBarFailure] = useState<string | null>(null)
  const openedWith = useRef(activeId)
  const chart = useAiChartContext()
  const [includeChart, setIncludeChart] = useState(true)
  const [draft, setDraft] = useState('')
  const end = useRef<HTMLDivElement | null>(null)
  const box = useRef<HTMLTextAreaElement | null>(null)
  const turns = conversation.state.turns
  const last = turns[turns.length - 1]

  // reopening the panel shows the conversation it was last showing, and picks up its run if that
  // was still going when the panel was closed
  useEffect(() => {
    const id = openedWith.current
    if (id === null) return
    let cancelled = false
    fetchAiConversation(id).then(
      (detail) => {
        if (cancelled) return
        load(turnsFromMessages(detail.messages))
        const run = getActiveRun()
        if (run === null || run.conversationId !== id) return
        if (detail.messages.some((message) => message.run_id === run.runId)) {
          setActiveRun(null) // it finished while the panel was closed and its answer is above
          return
        }
        void resume(run).then(() =>
          queryClient.invalidateQueries({ queryKey: queryKeys.aiConversations }),
        )
      },
      () => {
        if (!cancelled) setActiveAiConversation(null) // gone, or not this user's
      },
    )
    return () => {
      cancelled = true
    }
  }, [load, resume, queryClient])

  // keep the newest text in view as an answer arrives
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [turns.length, last?.answer, last?.steps.length, last?.status])

  const canSend = draft.trim() !== '' && !conversation.running
  const submit = () => {
    if (!canSend) return
    const question = draft.trim()
    setDraft('')
    // the first question of a new conversation creates it; a failure to do so fails the turn
    const sending = conversation.send(question, async () => {
      let id = getActiveAiConversation()
      if (id === null) {
        id = (await createAiConversation()).conversation_id
        setActiveAiConversation(id)
      }
      return { conversation_id: id, ...(includeChart && chart ? { chart: chartClaim(chart) } : {}) }
    })
    void sending.then(() => queryClient.invalidateQueries({ queryKey: queryKeys.aiConversations }))
  }
  const refreshList = () => queryClient.invalidateQueries({ queryKey: queryKeys.aiConversations })
  const select = async (id: string | null) => {
    setBarFailure(null)
    if (id === null) {
      setActiveAiConversation(null)
      conversation.clear()
      return
    }
    try {
      const detail = await fetchAiConversation(id)
      load(turnsFromMessages(detail.messages))
      setActiveAiConversation(id)
    } catch (error) {
      setBarFailure(`Could not open that conversation. ${reason(error)}`)
      void refreshList()
    }
  }
  const rename = async (id: string, title: string) => {
    setBarFailure(null)
    try {
      await renameAiConversation(id, title)
      await refreshList()
      return true
    } catch (error) {
      setBarFailure(`Could not rename it. ${reason(error)}`)
      return false
    }
  }
  const remove = async (id: string) => {
    setBarFailure(null)
    try {
      await archiveAiConversation(id)
      setActiveAiConversation(null)
      conversation.clear()
      await refreshList()
      return true
    } catch (error) {
      setBarFailure(`Could not delete it. ${reason(error)}`)
      return false
    }
  }
  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    submit()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <div className="mt-2 flex min-h-0 flex-1 flex-col gap-3">
      <Description className="text-sm text-tp-text-2">
        Answers use only your platform&apos;s stored data and cite their sources. The AI can be
        wrong: check important answers. This is research, not financial advice.
      </Description>
      <ConversationBar
        conversations={(stored.data ?? []).filter(
          (c) => c.message_count > 0 || c.conversation_id === activeId,
        )}
        activeId={activeId}
        busy={conversation.running}
        failure={barFailure}
        onSelect={(id) => void select(id)}
        onRename={rename}
        onDelete={remove}
      />
      <div aria-label="Context" role="group" className="flex flex-wrap gap-2 text-sm">
        {chart ? (
          includeChart ? (
            <>
              <Chip>{chart.symbol}</Chip>
              <Chip>{chart.timeframeLabel}</Chip>
              <Chip onRemove={() => setIncludeChart(false)} removeLabel="Remove chart context">
                Visible chart
              </Chip>
            </>
          ) : (
            <button
              type="button"
              onClick={() => setIncludeChart(true)}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
            >
              Add chart context
            </button>
          )
        ) : (
          <Chip>No chart open</Chip>
        )}
        <Chip>As-of: Live</Chip>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto" role="region" aria-label="Conversation">
        {turns.length === 0 ? (
          <div>
            <p className="text-tp-text-2">
              Ask about the chart you have open. Open an instrument first if you want it read.
            </p>
            <ul aria-label="Suggested questions" className="mt-3 flex flex-wrap gap-2">
              {suggestedPrompts(chart && includeChart ? chart : null).map((prompt) => (
                <li key={prompt}>
                  <button
                    type="button"
                    onClick={() => {
                      setDraft(prompt)
                      box.current?.focus()
                    }}
                    className="tp-target rounded-full border border-tp-line-strong bg-tp-surface px-3 text-sm text-tp-text hover:bg-tp-elevated"
                  >
                    {prompt}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <ol className="flex flex-col gap-4" aria-live="polite">
            {turns.map((turn) => (
              <AiTurnView key={turn.id} turn={turn} />
            ))}
          </ol>
        )}
        <div ref={end} />
      </div>
      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <label htmlFor="ai-question" className="sr-only">
          Ask the research AI
        </label>
        <textarea
          id="ai-question"
          ref={box}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKeyDown}
          maxLength={MAX_QUESTION}
          rows={2}
          placeholder="Ask a question"
          className="w-full resize-none rounded-tp-md border border-tp-line-strong bg-tp-surface p-2 text-tp-text"
        />
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={conversation.clear}
            disabled={turns.length === 0}
            className="tp-target rounded-tp-md px-2 text-sm text-tp-text-2 hover:bg-tp-surface disabled:opacity-50"
          >
            Clear conversation
          </button>
          {conversation.running ? (
            <button
              type="button"
              onClick={conversation.stop}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!canSend}
              className="tp-target rounded-tp-md bg-tp-accent px-4 font-semibold text-tp-on-accent disabled:opacity-50"
            >
              Send
            </button>
          )}
        </div>
      </form>
    </div>
  )
}

function Chip({
  children,
  onRemove,
  removeLabel,
}: {
  children: string
  onRemove?: () => void
  removeLabel?: string
}): JSX.Element {
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-tp-line-strong bg-tp-surface px-2 py-0.5 text-tp-text">
      {children}
      {onRemove && (
        <button
          type="button"
          aria-label={removeLabel}
          onClick={onRemove}
          className="inline-flex h-4 w-4 items-center justify-center rounded-full text-tp-text-2 hover:bg-tp-elevated"
        >
          <X aria-hidden="true" className="h-3 w-3" />
        </button>
      )}
    </span>
  )
}
