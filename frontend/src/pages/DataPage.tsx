import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react'
import { ArrowRight, Image, Music2, Pencil, Search, X } from 'lucide-react'
import type { NoteType } from '../api'
import { createCellEdits, type CellEdits } from '../cellEdits'
import { createRowSearch, matchRanges, normalizeSearch, type DataSearch, type SearchMode } from './dataSearch'
import { useDataRows } from './useDataRows'

function highlightText(text: string, search: DataSearch): ReactNode {
  const ranges = matchRanges(text, search)
  if (!ranges.length) return text
  const nodes: ReactNode[] = []
  let cursor = 0
  ranges.forEach(([start, end], index) => {
    if (start > cursor) nodes.push(text.slice(cursor, start))
    nodes.push(<mark key={index} className="rounded-[3px] bg-amber-200 px-0.5 text-slate-900">{text.slice(start, end)}</mark>)
    cursor = end
  })
  if (cursor < text.length) nodes.push(text.slice(cursor))
  return nodes
}

function splitCellContent(value: string) {
  const mediaMatches = [...value.matchAll(/\[sound:([^\]]+)\]|<(img|audio|video)\b[^>]*\bsrc=["']([^"']+)["'][^>]*>(?:[\s\S]*?<\/\2>)?/gi)]
  const media = mediaMatches.map((match) => {
    const filename = match[1] ?? match[3]?.split(/[\\/]/).pop() ?? ''
    return { filename, isSound: Boolean(match[1]) || match[2] !== 'img' }
  }).filter((item) => item.filename)
  const text = value
    .replace(/\[sound:[^\]]+\]/gi, ' ')
    .replace(/<img\b[^>]*>/gi, ' ')
    .replace(/<(audio|video)\b[^>]*>[\s\S]*?<\/\1>/gi, ' ')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()
  return { text, media, filename: media[0]?.filename, isSound: media[0]?.isSound ?? false }
}

export function DataPage({ noteType, edits: sharedEdits, onUpdate }: { noteType?: NoteType; edits?: CellEdits; onUpdate: (row: number, fieldOrder: number, value: string) => Promise<void> }) {
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const [edits] = useState(() => sharedEdits ?? createCellEdits())
  const columns = useMemo(() => {
    if (!noteType) return []
    return noteType.fields.map((field) => {
      const values = noteType.notes.slice(0, 300).map((row) => row[field.order] ?? '')
      const populated = values.filter((value) => value.trim())
      const parts = populated.map(splitCellContent)
      const mediaOnly = parts.filter((item) => item.filename && !item.text).length
      const mixed = parts.filter((item) => item.filename && item.text).length
      const mediaName = /^(sound|audio|voice|media|image|photo|음성|소리|미디어|이미지)$/i.test(field.name.trim())
      // Only treat as media-only column when cells are mostly media without accompanying text.
      const media = mediaName || (populated.length > 0 && mediaOnly / populated.length >= 0.7 && mixed / populated.length < 0.3)
      if (media) return { media: true, minWidth: 184, track: '184px' }

      const lengths = parts.map((item, index) => (item.text || populated[index]).replace(/<[^>]*>/g, '').trim().length).sort((a, b) => a - b)
      const typical = lengths.length ? lengths[Math.min(lengths.length - 1, Math.floor(lengths.length * 0.85))] : field.name.length
      const density = values.length ? populated.length / values.length : 0
      const effectiveLength = typical * (0.25 + density * 0.75)
      const primaryText = density > 0.1 && /(meaning|definition|example|sentence|뜻|의미|예문|설명)/i.test(field.name)
      const secondaryText = density > 0.1 && /^(note|memo|비고|메모)$/i.test(field.name)
      const minWidth = Math.max(primaryText ? 160 : mixed > 0 ? 200 : 112, Math.min(260, 92 + effectiveLength * 4))
      const weight = Math.max(0.8, Math.min(2.7, 0.75 + effectiveLength / 13 + (primaryText ? 0.55 : secondaryText ? 0.1 : 0) + (mixed > 0 ? 0.35 : 0)))
      return { media: false, minWidth, track: `minmax(${minWidth}px, ${weight.toFixed(2)}fr)` }
    })
  }, [noteType])
  const [mode, setMode] = useState<SearchMode>('latin')
  const search = useMemo(() => ({ mode, needle: normalizeSearch(query.trim(), mode) }), [mode, query])
  const { needle } = search
  const searchRows = useMemo(() => createRowSearch(noteType?.notes ?? [], mode), [noteType?.notes, mode])
  const visibleRows = useMemo(() => searchRows(needle), [needle, searchRows])
  const helpId = useId()
  const [active, setActive] = useState({ row: 0, column: 0 })
  const pendingFocus = useRef(false)
  const focused = useMemo(() => Math.max(0, visibleRows.indexOf(active.row)), [active.row, visibleRows])
  const { positions, offsets } = useDataRows(tableRef, visibleRows, focused, JSON.stringify([noteType?.id, mode, needle]))
  const focusColumn = active.column < columns.length ? active.column : 0
  const changeQuery = (next: string) => {
    setQuery(next)
    setActive({ row: 0, column: 0 })
  }
  const focusCell = (position: number, column: number) => {
    if (position < 0 || position >= visibleRows.length || column < 0 || column >= columns.length) return
    pendingFocus.current = true
    setActive({ row: visibleRows[position], column })
  }

  const navigate = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!(event.target instanceof HTMLElement) || !event.target.matches('[data-edit]')) return
    let position = focused
    let column = focusColumn
    switch (event.key) {
      case 'ArrowUp': position--; break
      case 'ArrowDown': position++; break
      case 'ArrowLeft': column--; break
      case 'ArrowRight': column++; break
      case 'Home': column = 0; if (event.ctrlKey || event.metaKey) position = 0; break
      case 'End': column = columns.length - 1; if (event.ctrlKey || event.metaKey) position = visibleRows.length - 1; break
      default: return
    }
    event.preventDefault()
    focusCell(position, column)
  }

  useLayoutEffect(() => {
    if (!pendingFocus.current) return
    const target = tableRef.current?.querySelector<HTMLElement>('[data-edit][tabindex="0"], textarea[data-active]')
    if (!target) return
    pendingFocus.current = false
    target.focus({ preventScroll: true })
    target.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [active])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'f') return
      const target = event.target instanceof HTMLElement ? event.target : null
      if (target && target !== searchRef.current && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return
      event.preventDefault()
      searchRef.current?.focus()
      searchRef.current?.select()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (!needle || tableRef.current?.contains(document.activeElement)) return
    const mark = tableRef.current?.querySelector('mark')
    if (typeof mark?.scrollIntoView === 'function') mark.scrollIntoView({ inline: 'center', block: 'nearest' })
  }, [mode, needle, visibleRows])

  if (!noteType) return null
  const template = columns.map((column) => column.track).join(' ')
  const minimumWidth = columns.reduce((sum, column) => sum + column.minWidth, 0)
  return <section className="mx-auto grid h-full min-h-0 w-full min-w-0 max-w-[1420px] flex-1 grid-rows-[auto_minmax(0,1fr)] overflow-hidden rounded-[18px] border border-slate-200/70 bg-white shadow-card lg:rounded-[22px]">
    <div className="flex min-w-0 flex-wrap items-center gap-3 border-b border-slate-100 px-4 py-3.5 lg:px-5 lg:py-4">
      <h2 className="text-lg font-semibold">카드 데이터</h2>
      <div className="relative min-w-36 max-w-80 flex-1">
        <Search aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
        <input
          ref={searchRef}
          value={query}
          onChange={(event) => changeQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return
            if (event.key === 'Enter' || event.key === 'ArrowDown') {
              event.preventDefault()
              focusCell(0, 0)
              return
            }
            if (event.key !== 'Escape') return
            event.preventDefault()
            if (query) changeQuery('')
            else event.currentTarget.blur()
          }}
          aria-label="카드 내용 검색"
          placeholder="어느 칸이든 검색"
          title="Ctrl+F"
          className="h-10 w-full rounded-xl border border-slate-200 bg-slate-50 pl-9 pr-9 text-sm text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-indigo-300 focus:bg-white focus:ring-4 focus:ring-indigo-100"
        />
        {query && <button type="button" aria-label="검색어 지우기" onClick={() => { changeQuery(''); searchRef.current?.focus() }} className="absolute right-2 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-md text-slate-400 hover:bg-slate-200/70 hover:text-slate-700"><X size={14} /></button>}
      </div>
      <select aria-label="검색 방식" value={mode} onChange={(event) => setMode(event.target.value as SearchMode)}
        title="라틴 부호 무시를 선택하면 병음 성조와 악센트를 생략해도 찾을 수 있습니다."
        className="h-10 rounded-xl border border-slate-200 bg-slate-50 px-2 text-sm text-slate-700 focus-visible:outline-indigo-600">
        <option value="latin">라틴 부호 무시</option>
        <option value="plain">일반</option>
      </select>
      <span role="status" className="ml-auto rounded-full bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700">
        {needle
          ? `노트 ${visibleRows.length.toLocaleString()} / ${noteType.notes.length.toLocaleString()}개`
          : `노트 ${noteType.notes.length.toLocaleString()}개${noteType.card_count == null ? '' : ` · 카드 ${noteType.card_count.toLocaleString()}개`}`}
      </span>
    </div>
    <p id={helpId} className="sr-only">방향키로 셀 이동, Enter 또는 F2로 편집, Enter로 저장, Shift+Enter로 줄바꿈, Escape로 취소합니다.</p>
    <div ref={tableRef} role="table" aria-label="카드 데이터" aria-describedby={helpId}
      aria-rowcount={visibleRows.length + 1} aria-colcount={columns.length} onKeyDown={navigate}
      onFocusCapture={(event) => {
        const cell = event.target.closest<HTMLElement>('[data-column]')
        if (!cell) return
        const row = Number(cell.dataset.row)
        const column = Number(cell.dataset.column)
        if (row !== active.row || column !== active.column) setActive({ row, column })
      }}
      className="min-h-0 min-w-0 scroll-pt-12 overflow-auto [overflow-anchor:none]">
      <div role="rowgroup" style={{ minWidth: minimumWidth }}>
        <div role="row" aria-rowindex={1} className="sticky top-0 z-10 grid border-b border-slate-100 bg-slate-50" style={{ gridTemplateColumns: template }}>
          {noteType.fields.map((field) => <div role="columnheader" key={field.order} className="min-w-0 whitespace-nowrap px-4 py-3 text-xs font-bold text-slate-600">{field.name}</div>)}
        </div>
        <div role="presentation" className="relative" style={{ height: offsets?.[visibleRows.length] }}>
          {positions.map((position) => {
            const row = visibleRows[position]
            return <div role="row" key={row} aria-rowindex={position + 2} data-position={position}
              className={`grid border-b border-slate-100 hover:bg-indigo-50/30 ${offsets ? 'absolute inset-x-0' : ''}`}
              style={{ gridTemplateColumns: template, top: offsets?.[position] }}>
              {noteType.fields.map((field, column) => (
                <div role="cell" key={field.order} data-row={row} data-column={column} className="min-w-0 px-2 py-2 text-sm text-slate-600">
                  <DataValue edits={edits} row={row} fieldOrder={field.order} fieldName={field.name}
                    value={noteType.notes[row][field.order]} search={search} active={focused === position && column === focusColumn}
                    onUpdate={onUpdate} />
                </div>
              ))}
            </div>
          })}
        </div>
      </div>
      {needle && visibleRows.length === 0 && <div className="px-6 py-16 text-center">
        <p className="text-sm text-slate-500">‘{query.trim()}’이 들어간 노트가 없습니다.</p>
        <button type="button" onClick={() => { changeQuery(''); searchRef.current?.focus() }} className="mt-3 text-sm font-semibold text-indigo-600">전체 노트 보기</button>
      </div>}
    </div>
  </section>
}

function MediaChip({ filename, isSound, search, active }: { filename: string; isSound: boolean; search: DataSearch; active: boolean }) {
  const MediaIcon = isSound ? Music2 : Image
  return <button tabIndex={active ? 0 : -1} onClick={() => { sessionStorage.setItem('ankihelper:media-focus', filename); window.dispatchEvent(new CustomEvent('ankihelper:navigate', { detail: 'media' })) }} title="미디어 관리에서 확인" className="inline-flex h-8 max-w-full min-w-0 items-center gap-1.5 rounded-lg bg-violet-50 px-2 text-left text-[11px] font-semibold text-violet-700 hover:bg-violet-100">
    <MediaIcon size={13} className="shrink-0" /><span className="min-w-0 truncate">{highlightText(filename, search)}</span><ArrowRight size={12} className="shrink-0 opacity-60" />
  </button>
}

const DataValue = memo(function DataValue({ edits, row, fieldOrder, fieldName, value = '', search, active, onUpdate }: {
  edits: CellEdits
  row: number
  fieldOrder: number
  fieldName: string
  value?: string
  search: DataSearch
  active: boolean
  onUpdate: (row: number, fieldOrder: number, value: string) => Promise<void>
}) {
  const key = row + ':' + fieldOrder
  const [editing, setEditing] = useState(() => edits.get(key) !== undefined)
  const [draft, setDraft] = useState(() => edits.get(key) ?? value)
  const [saving, setSaving] = useState(false)
  const skipBlur = useRef(false)
  useEffect(() => { if (!editing) setDraft(value) }, [value, editing])
  const editButton = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef(false)
  useLayoutEffect(() => {
    if (!editing && restoreFocus.current) {
      restoreFocus.current = false
      if (document.activeElement === document.body) editButton.current?.focus()
    }
  }, [editing])
  const { text, media } = useMemo(() => splitCellContent(value), [value])
  const label = `노트 ${row + 1} ${fieldName} 편집`
  const begin = () => {
    skipBlur.current = false
    setEditing(true)
  }
  const editorButton = {
    ref: editButton, 'data-edit': '', tabIndex: active ? 0 : -1,
    title: '더블클릭, Enter 또는 F2로 수정',
    onDoubleClick: begin,
    onClick: (event: { detail: number }) => { if (!event.detail) begin() },
    onKeyDown: (event: ReactKeyboardEvent) => {
      if (event.nativeEvent.isComposing || !['F2', 'Enter', ' '].includes(event.key)) return
      event.preventDefault()
      begin()
    },
  }

  const change = (next: string) => {
    setDraft(next)
    if (next === value) {
      edits.clear(key)
      return
    }
    edits.stage(key, next, async () => {
      setSaving(true)
      try {
        await onUpdate(row, fieldOrder, next)
        setEditing(false)
      } finally {
        setSaving(false)
      }
    })
  }

  if (editing) return <textarea aria-label={label} data-active={active || undefined} autoFocus={edits.get(key) === undefined} rows={Math.min(4, Math.max(1, draft.split('\n').length))}
    value={draft} onChange={(event) => change(event.target.value)}
    onBlur={() => {
      if (skipBlur.current) { skipBlur.current = false; return }
      if (edits.get(key) === undefined) setEditing(false)
      else void edits.commit(key)
    }}
    onKeyDown={(event) => {
      if (event.nativeEvent.isComposing || saving) return
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault()
        restoreFocus.current = true
        event.currentTarget.blur()
      } else if (event.key === 'Escape') {
        event.preventDefault()
        restoreFocus.current = true
        skipBlur.current = true
        edits.clear(key)
        setDraft(value)
        setEditing(false)
      }
    }} disabled={saving} className="min-h-9 w-full resize-none rounded-lg border border-indigo-300 bg-white px-2.5 py-2 text-sm leading-5 text-slate-700 outline-none ring-2 ring-indigo-100" />

  const chips = media.map((item, index) => <MediaChip key={index} filename={item.filename} isSound={item.isSound} search={search} active={active} />)
  if (media.length && !text) {
    return <div className="flex min-h-9 w-full items-start gap-1">
      <button {...editorButton} aria-label={label} onClick={begin} className="shrink-0 rounded-lg p-2 text-slate-600 hover:bg-indigo-50"><Pencil size={15} /></button>
      <div className="flex min-w-0 flex-wrap gap-1.5">{chips}</div>
    </div>
  }

  if (media.length) {
    return <div className="flex min-h-9 w-full flex-col gap-1.5 rounded-lg px-1.5 py-1.5 hover:bg-indigo-50">
      <button {...editorButton} className="w-full text-left leading-5">
        <span className="line-clamp-2 whitespace-pre-wrap text-slate-700">{highlightText(text, search)}</span>
      </button>
      <div className="flex flex-wrap gap-1.5">{chips}</div>
    </div>
  }

  return <button {...editorButton} aria-label={value ? undefined : label} className="block min-h-9 w-full rounded-lg px-2.5 py-2 text-left leading-5 hover:bg-indigo-50">{value ? <span className="line-clamp-2 whitespace-pre-wrap">{highlightText(value, search)}</span> : <span className="text-slate-300">—</span>}</button>
})

