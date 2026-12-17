import { useState } from 'react'
import { Copy, Plus, Trash2 } from 'lucide-react'
import type { NoteType, RowInput } from '../api'
import { Dialog } from '../components/Dialog'

export type RowActionsProps = {
  onRows?: (input: RowInput) => Promise<boolean>
  onAddOpenChange?: (open: boolean) => void
  busy?: boolean
}

const button = 'inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 px-3 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-indigo-600 disabled:opacity-40'
const field = 'w-full min-w-0 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-indigo-600'

export function NoteRowActions({ noteType, checked, onRows, onAddOpenChange, busy }: RowActionsProps & {
  noteType: NoteType
  checked: Set<number>
}) {
  const [adding, setAdding] = useState(false)
  const toggle = (open: boolean) => {
    setAdding(open)
    onAddOpenChange?.(open)
  }
  const apply = (action: 'duplicate' | 'delete') => {
    if (checked.size) void onRows?.({ action, rows: [...checked].sort((a, b) => a - b) })
  }

  return <>
    <button type="button" className={button} disabled={busy} onClick={() => toggle(true)}>
      <Plus aria-hidden size={15} />노트 추가
    </button>
    <button type="button" className={button} disabled={busy || !checked.size} onClick={() => apply('duplicate')}
      title="선택한 노트를 학습 기록 없이 새 노트로 복제합니다.">
      <Copy aria-hidden size={15} />복제
    </button>
    <button type="button" className={button} disabled={busy || !checked.size} onClick={() => apply('delete')}
      title="선택한 노트와 연결된 카드를 삭제합니다.">
      <Trash2 aria-hidden size={15} />삭제
    </button>
    {adding && <AddNoteDialog noteType={noteType} busy={busy} onCancel={() => toggle(false)}
      onAdd={async (input) => { if (await onRows?.(input)) toggle(false) }} />}
  </>
}

function AddNoteDialog({ noteType, busy, onCancel, onAdd }: {
  noteType: NoteType
  busy?: boolean
  onCancel: () => void
  onAdd: (input: RowInput) => Promise<void>
}) {
  const [values, setValues] = useState<string[]>(() => noteType.fields.map(() => ''))
  const [deck, setDeck] = useState(noteType.decks?.[0]?.id)
  const ready = !busy && values.some(value => value.trim())

  return <Dialog label="노트 추가" onDismiss={busy ? undefined : onCancel}>
    <form className="flex max-h-[calc(100vh-32px)] w-full max-w-xl flex-col overflow-hidden rounded-[22px] bg-white text-sm shadow-2xl"
      onKeyDown={(event) => {
        if (event.key !== 'Enter' || !(event.ctrlKey || event.metaKey) || event.nativeEvent.isComposing) return
        event.preventDefault()
        event.currentTarget.requestSubmit()
      }}
      onSubmit={(event) => {
        event.preventDefault()
        if (ready) void onAdd({ action: 'add', rows: [], values, deck_id: deck })
      }}>
      <header className="shrink-0 border-b px-5 py-4">
        <h2 className="text-lg font-semibold">노트 추가</h2>
        <p className="truncate text-xs text-slate-600">{noteType.name}</p>
      </header>
      <fieldset disabled={busy} className="min-h-0 min-w-0 space-y-3 overflow-y-auto p-5">
        {noteType.fields.map(({ name, order }, index) => <label key={order} className="grid gap-1">
          {name}
          <textarea autoFocus={!index} rows={2} className={field} value={values[order]}
            onChange={(event) => {
              const next = values.slice()
              next[order] = event.target.value
              setValues(next)
            }} />
        </label>)}
        {!!noteType.decks?.length && <label className="grid gap-1">새 카드의 기본 덱
          <select className={field} value={deck} onChange={(event) => setDeck(event.target.value)}>
            {noteType.decks.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>}
      </fieldset>
      <footer className="flex shrink-0 items-center gap-2 border-t bg-slate-50 px-5 py-3">
        <span className="mr-auto text-xs text-slate-600">Ctrl+Enter로 추가</span>
        <button className={button} type="button" disabled={busy} onClick={onCancel}>취소</button>
        <button className="h-9 rounded-lg bg-indigo-600 px-4 text-white hover:bg-indigo-700 disabled:opacity-40" disabled={!ready} type="submit">추가</button>
      </footer>
    </form>
  </Dialog>
}
