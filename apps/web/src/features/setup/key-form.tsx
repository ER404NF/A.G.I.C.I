import { useId, useState, type FormEvent, type JSX } from 'react'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { PasswordInput } from '../../components/ui/password-input'
import {
  useRemoveKeys,
  useSaveKeys,
  type KeyField,
  type KeySet,
} from '../../services/setup.service'

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'The app did not answer. Nothing was changed.'
}

function KeyInput({
  field,
  value,
  onChange,
}: {
  field: KeyField
  value: string
  onChange: (value: string) => void
}): JSX.Element {
  const id = useId()
  const shared = {
    id,
    value,
    autoComplete: 'off',
    autoCapitalize: 'none',
    spellCheck: false,
    onChange: (event: { target: { value: string } }) => onChange(event.target.value),
  }
  return (
    <Field id={id} label={field.label}>
      {field.secret ? (
        <PasswordInput {...shared} noun={field.label} />
      ) : (
        <Input {...shared} type="email" />
      )}
    </Field>
  )
}

/** Enter, replace or remove the keys of one connection. A saved value is never shown again. */
export function KeyForm({ keySet, title }: { keySet: KeySet; title: string }): JSX.Element {
  const save = useSaveKeys(keySet.id)
  const remove = useRemoveKeys(keySet.id)
  const complete = keySet.fields.every((field) => field.configured)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [values, setValues] = useState<Record<string, string>>({})
  const noun = keySet.fields.every((field) => !field.secret) ? 'value' : 'key'
  const ready = keySet.fields.every((field) => (values[field.name] ?? '').trim() !== '')

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!ready || save.isPending) return
    const typed = Object.fromEntries(keySet.fields.map((f) => [f.name, values[f.name] ?? '']))
    try {
      await save.mutateAsync(typed)
      setValues({})
      setEditing(false)
    } catch {
      // shown below; what was typed stays so it can be corrected
    }
  }

  if (complete && !editing) {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-sm text-tp-text">Your {noun} is saved on this computer.</p>
        {confirming ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-tp-text">Remove the saved {noun}?</span>
            <Button
              disabled={remove.isPending}
              onClick={() => remove.mutate(undefined, { onSettled: () => setConfirming(false) })}
            >
              Yes, remove
            </Button>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Keep it
            </Button>
          </div>
        ) : (
          <div className="flex flex-wrap gap-2">
            <Button aria-label={`Replace: ${title}`} onClick={() => setEditing(true)}>
              Replace
            </Button>
            <Button
              variant="ghost"
              aria-label={`Remove: ${title}`}
              onClick={() => setConfirming(true)}
            >
              Remove
            </Button>
          </div>
        )}
        {remove.isError && (
          <p role="alert" className="text-sm text-tp-danger">
            {message(remove.error)}
          </p>
        )}
      </div>
    )
  }

  return (
    <form
      onSubmit={(event) => void submit(event)}
      aria-label={title}
      autoComplete="off"
      className="flex flex-col gap-3"
    >
      <div className="grid gap-3 sm:grid-cols-2">
        {keySet.fields.map((field) => (
          <KeyInput
            key={field.name}
            field={field}
            value={values[field.name] ?? ''}
            onChange={(value) => setValues((old) => ({ ...old, [field.name]: value }))}
          />
        ))}
      </div>
      {save.isError && (
        <p role="alert" className="text-sm text-tp-danger">
          {message(save.error)}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
          {save.isPending ? 'Saving…' : 'Save'}
        </Button>
        {editing && (
          <Button
            variant="ghost"
            onClick={() => {
              setValues({})
              save.reset()
              setEditing(false)
            }}
          >
            Cancel
          </Button>
        )}
      </div>
    </form>
  )
}
