// M7.75: keyboard shortcuts as a pure function. It returns the command to run and whether the
// browser default must be suppressed; it never runs anything itself. Shortcuts are NOT intercepted
// while the user types in a text field, except Escape, which cancels the edit (intended).
export type ShortcutCommand =
  | 'CANCEL_OR_DESELECT'
  | 'CANCEL_TEXT_EDIT'
  | 'DELETE'
  | 'REPORT_LOCKED'
  | 'UNDO'
  | 'REDO'
  | 'COPY'
  | 'PASTE'
  | 'DUPLICATE'

export interface KeyInput {
  key: string
  ctrlKey: boolean
  metaKey: boolean
  shiftKey: boolean
  altKey: boolean
}

export interface ShortcutContext {
  platform: 'mac' | 'other'
  targetIsTextInput: boolean // focus is in an input, textarea or contenteditable
  hasSelection: boolean
  selectionLocked: boolean
  editingDrawingText: boolean
}

export interface ShortcutResult {
  command: ShortcutCommand
  preventDefault: boolean
}

function result(command: ShortcutCommand): ShortcutResult {
  return { command, preventDefault: true }
}

export function resolveShortcut(input: KeyInput, context: ShortcutContext): ShortcutResult | null {
  const key = input.key.length === 1 ? input.key.toLowerCase() : input.key
  if (key === 'Escape') {
    return result(context.editingDrawingText ? 'CANCEL_TEXT_EDIT' : 'CANCEL_OR_DESELECT')
  }
  if (context.targetIsTextInput) return null // never steal editing keys

  // the platform's command modifier; the other one, and Alt, mean a different shortcut
  const mod = context.platform === 'mac' ? input.metaKey : input.ctrlKey
  const wrongMod = context.platform === 'mac' ? input.ctrlKey : input.metaKey
  if (input.altKey || wrongMod) return null

  if (!mod) {
    if ((key === 'Delete' || key === 'Backspace') && !input.shiftKey && context.hasSelection) {
      return result(context.selectionLocked ? 'REPORT_LOCKED' : 'DELETE')
    }
    return null
  }
  switch (key) {
    case 'z':
      return result(input.shiftKey ? 'REDO' : 'UNDO')
    case 'y':
      return input.shiftKey ? null : result('REDO')
    case 'c':
      return context.hasSelection && !input.shiftKey ? result('COPY') : null
    case 'v':
      return input.shiftKey ? null : result('PASTE')
    case 'd':
      return context.hasSelection && !input.shiftKey ? result('DUPLICATE') : null
    default:
      return null
  }
}
