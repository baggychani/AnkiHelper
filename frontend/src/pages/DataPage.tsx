import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react'
import { ClipboardPlus, ListFilter, Pencil, Search, X } from 'lucide-react'
import type { NoteType, PasteInput, RowInput, ToolInput } from '../api'
import { createCellEdits, type CellEdits } from '../cellEdits'
import { MediaChip } from '../components/MediaChip'
import { splitCellContent } from './cellContent'
import { cellRange, copyRange, pasteRows, type Cell } from './dataClipboard'
import { createRowSearch, matchRanges, normalizeSearch, type DataSearch, type SearchMode } from './dataSearch'
import { FilterControls, type ColumnFilter } from './FilterControls'
import { NoteRowActions, type RowActionsProps } from './NoteRowActions'
import { NoteTools } from './NoteTools'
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

type DataPageProps = RowActionsProps & {
  noteType?: NoteType
  edits?: CellEdits
  onUpdate: (row: number, fieldOrder: number, value: string) => Promise<void>
  onPasteRange?: (input: PasteInput) => void
  onTools?: (input: ToolInput) => Promise<boolean>
  actions?: ReactNode
}

export function DataPage({ noteType, ...props }: DataPageProps) {
  if (!noteType) return null
  const schema = JSON.stringify([noteType.id, noteType.fields.map(field => field.name)])
  return <DataGrid key={schema} noteType={noteType} {...props} />
}

function filterRows(noteType: NoteType, rows: number[], filters: ColumnFilter[], mode: SearchMode) {
  if (!filters.length) return rows
  const tests = filters.map(({ column, operator, value }) => {
    // Exact comparisons must not make accented spellings or case variants bulk-edit targets.
    const target = operator === 'exact' ? value.normalize('NFC') : normalizeSearch(value, mode)
    const matches = (text: string) => {
      if (operator === 'exact') return text.normalize('NFC') === target
      if (operator === 'empty' || operator === 'filled') return !!text.trim()
      const folded = normalizeSearch(text, mode)
      return operator === 'prefix' ? folded.startsWith(target) : folded.includes(target)
    }
    return (row: number) => {
      const found = typeof column === 'number' ? matches(noteType.notes[row][column] ?? '')
        : noteType[column]?.[row]?.some(matches) ?? false
      return operator === 'empty' ? !found : found
    }
  })
  return rows.filter(row => tests.every(test => test(row)))
}

function noteDetails(noteType: NoteType, row: number) {
  if (!noteType.tags && !noteType.row_decks) return ''
  return `덱 ${noteType.row_decks?.[row]?.join(', ') || '없음'} · 태그 ${noteType.tags?.[row]?.join(', ') || '없음'}`
}

function clipboardCell(target: EventTarget) {
  if (!(target instanceof HTMLElement) || target.closest('input, textarea, [contenteditable]')) return
  const cell = target.closest<HTMLElement>('[data-column]')
  const row = cell?.closest<HTMLElement>('[data-position]')
  if (cell && row) return { position: Number(row.dataset.position), column: Number(cell.dataset.column) }
}

function DataGrid({ noteType, edits: sharedEdits, onUpdate, onPasteRange, onRows, onAddOpenChange,
  onTools, busy, actions }: DataPageProps & { noteType: NoteType }) {
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)
  const [panel, setPanel] = useState<'append' | 'filter' | null>(null)
  const filterTrigger = useRef<HTMLButtonElement>(null)
  const pasteTrigger = useRef<HTMLButtonElement>(null)
  const tableRef = useRef<HTMLDivElement>(null)
  const [edits] = useState(() => sharedEdits ?? createCellEdits())
  const columns = useMemo(() => {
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
  const searchRows = useMemo(() => createRowSearch(noteType.notes, mode), [noteType.notes, mode])
  const [filters, setFilters] = useState<ColumnFilter[]>([])
  const filtered = !!needle || filters.length > 0
  const visibleRows = useMemo(() => filterRows(noteType, searchRows(needle), filters, mode),
    [filters, mode, needle, noteType, searchRows])
  const [checked, setChecked] = useState<Set<number>>(() => new Set())
  const toolRows = useMemo(() => checked.size ? visibleRows.filter(row => checked.has(row)) : visibleRows, [checked, visibleRows])
  const checkAnchor = useRef<number | null>(null)
  const clearChecks = () => {
    checkAnchor.current = null
    setChecked(current => current.size ? new Set() : current)
  }
  // Compact cell edits keep the schema and row indices. A new workspace, filter or
  // row count invalidates selections, including rows outside the virtual viewport.
  useLayoutEffect(clearChecks, [noteType.fields, noteType.notes.length, mode, needle, filters])
  useLayoutEffect(() => {
    if (!filtered) return
    setChecked(current => {
      if (!current.size) return current
      const visible = visibleRows.filter(row => current.has(row))
      return visible.length === current.size ? current : new Set(visible)
    })
    if (checkAnchor.current !== null && !visibleRows.includes(checkAnchor.current)) checkAnchor.current = null
  }, [filtered, visibleRows])
  const toggleRow = (position: number, extend = false) => {
    const row = visibleRows[position]
    const from = extend && checkAnchor.current !== null ? visibleRows.indexOf(checkAnchor.current) : -1
    const next = new Set(checked)
    const start = from < 0 ? position : from
    for (let i = Math.min(start, position); i <= Math.max(start, position); i++) {
      if (checked.has(row)) next.delete(visibleRows[i])
      else next.add(visibleRows[i])
    }
    checkAnchor.current = row
    setChecked(next)
  }
  const helpId = useId()
  const [active, setActive] = useState({ row: 0, column: 0 })
  const [anchor, setAnchor] = useState<(Cell & { rows: number[] }) | null>(null)
  const pendingFocus = useRef<'cell' | 'checkbox' | null>(null)
  const focused = useMemo(() => Math.max(0, visibleRows.indexOf(active.row)), [active.row, visibleRows])
  const { positions, offsets } = useDataRows(tableRef, visibleRows, focused, JSON.stringify([noteType.id, mode, needle, filters]))
  const focusColumn = active.column < columns.length ? active.column : 0
  const cursor = { position: focused, column: focusColumn }
  // A filter or a fresh set of notes invalidates positions in a prior selection.
  const start = anchor?.rows === visibleRows ? anchor : null
  const selection = start ? cellRange(start, cursor) : null
  const changeQuery = (next: string) => {
    if (panel === 'append') setPanel(null)
    setQuery(next)
    setAnchor(null)
    setActive({ row: 0, column: 0 })
  }
  const applyRows = async (input: RowInput) => {
    if (!await onRows?.(input)) return false
    clearChecks()
    setAnchor(null)
    if (input.action !== 'delete') {
      if (input.action === 'add') {
        setQuery('')
        setFilters([])
      }
      pendingFocus.current = 'cell'
      setActive({ row: noteType.notes.length, column: 0 })
    }
    return true
  }
  const focusCell = (position: number, column: number, extend = false) => {
    if (position < 0 || position >= visibleRows.length || column < 0 || column >= columns.length) return
    pendingFocus.current = 'cell'
    setAnchor(extend ? start ?? { ...cursor, rows: visibleRows } : null)
    setActive({ row: visibleRows[position], column })
  }

  const navigate = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!(event.target instanceof HTMLElement)) return
    const checkbox = event.target.matches('[data-row-check]')
    if (!checkbox && !event.target.matches('[data-edit]')) return
    let position = focused
    let column = checkbox ? -1 : focusColumn
    switch (event.key) {
      case 'Escape': setAnchor(null); return
      case 'ArrowUp': position--; break
      case 'ArrowDown': position++; break
      case 'ArrowLeft': column--; break
      case 'ArrowRight': column++; break
      case 'Home': column = 0; if (event.ctrlKey || event.metaKey) position = 0; break
      case 'End': column = columns.length - 1; if (event.ctrlKey || event.metaKey) position = visibleRows.length - 1; break
      default: return
    }
    event.preventDefault()
    if (onRows && column === -1 && !event.shiftKey) {
      if (position < 0 || position >= visibleRows.length) return
      pendingFocus.current = 'checkbox'
      setAnchor(null)
      setActive({ row: visibleRows[position], column: 0 })
      return
    }
    focusCell(position, column, event.shiftKey)
  }

  useLayoutEffect(() => {
    if (!pendingFocus.current) return
    const target = tableRef.current?.querySelector<HTMLElement>(pendingFocus.current === 'checkbox'
      ? '[data-row-check][tabindex="0"]' : '[data-edit][tabindex="0"], textarea[data-active]')
    if (!target) return
    pendingFocus.current = null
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

  const template = (onRows ? '44px ' : '') + columns.map((column) => column.track).join(' ')
  const minimumWidth = columns.reduce((sum, column) => sum + column.minWidth, onRows ? 44 : 0)
  const allChecked = visibleRows.length > 0 && checked.size === visibleRows.length
  const details = visibleRows.length ? noteDetails(noteType, visibleRows[focused]) : ''
  return <section className="mx-auto grid h-full min-h-0 w-full min-w-0 max-w-[1420px] flex-1 grid-rows-[auto_minmax(0,1fr)] overflow-hidden rounded-[18px] border border-slate-200/70 bg-white shadow-card lg:rounded-[22px]">
    <div className="data-heading flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2.5 border-b border-slate-100 px-4 py-3 lg:px-5">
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
      <button type="button" role="switch" aria-checked={mode === 'latin'} aria-label="라틴 부호 무시"
        onClick={() => setMode(mode === 'latin' ? 'plain' : 'latin')}
        title="켜면 병음 성조와 라틴 문자 악센트를 생략해도 찾을 수 있습니다."
        className="group inline-flex h-9 shrink-0 items-center gap-2 rounded-lg px-1 text-sm text-slate-700">
        <span aria-hidden className="flex h-[18px] w-8 items-center rounded-full bg-slate-300 p-[3px] transition-colors duration-200 group-aria-checked:bg-indigo-600">
          <span className="size-3 rounded-full bg-white shadow-sm transition-transform duration-200 ease-[cubic-bezier(.22,1,.36,1)] group-aria-checked:translate-x-[14px]" />
        </span>
        라틴 부호 무시
      </button>
      {(actions || onPasteRange || onRows || onTools) && <span className="ml-auto min-w-0 flex-1 truncate text-right text-xs text-slate-600" aria-live="polite" title={details || undefined}>
          {checked.size > 0
            ? <>노트 {checked.size.toLocaleString()}개 선택 · <button type="button" className="underline" onClick={clearChecks}>선택 해제</button></>
            : selection
              ? `${selection.bottom - selection.top + 1}행 × ${selection.right - selection.left + 1}열 선택 · Ctrl+C 복사 · Ctrl+V 붙여넣기`
              : details || 'Shift + 클릭으로 범위 선택 · Ctrl+C 복사 · Ctrl+V 붙여넣기'}
      </span>}
      <span role="status" className="shrink-0 rounded-full bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700">
        {filtered
          ? `노트 ${visibleRows.length.toLocaleString()} / ${noteType.notes.length.toLocaleString()}개`
          : `노트 ${noteType.notes.length.toLocaleString()}개${noteType.card_count == null ? '' : ` · 카드 ${noteType.card_count.toLocaleString()}개`}`}
      </span>
      <div role="toolbar" aria-label="카드 데이터 도구" className="data-toolbar" onKeyDown={navigateTools}>
        {onRows && <NoteRowActions noteType={noteType} checked={checked} onRows={applyRows} onAddOpenChange={onAddOpenChange} busy={busy} />}
        {onPasteRange && !filtered && <button type="button" ref={pasteTrigger} title="새 노트로 붙여넣기"
          aria-expanded={panel === 'append'} onClick={() => setPanel(panel === 'append' ? null : 'append')}>
          <ClipboardPlus aria-hidden size={17} />새 노트로 붙여넣기
        </button>}
        <button type="button" ref={filterTrigger} data-section data-active={filters.length > 0} title="열 필터"
          aria-expanded={panel === 'filter'} onClick={() => setPanel(panel === 'filter' ? null : 'filter')}>
          <ListFilter aria-hidden size={17} />열 필터
        </button>
        {onTools && <NoteTools noteType={noteType} rows={toolRows} scope={checked.size ? 'selected' : filtered ? 'filtered' : 'all'}
          busy={busy} onTools={onTools} />}
        {actions}
      </div>
      <FilterControls noteType={noteType} filters={filters} open={panel === 'filter'}
        onClose={() => { setPanel(null); filterTrigger.current?.focus() }}
        onChange={next => {
          setFilters(next)
          setAnchor(null)
          setActive({ row: 0, column: 0 })
        }} />
      {onPasteRange && !filtered && panel === 'append' && <AppendNotes onPasteRange={onPasteRange}
        close={() => { setPanel(null); pasteTrigger.current?.focus() }} />}
    </div>
    <p id={helpId} className="sr-only">방향키로 셀 이동, {onRows && 'Ctrl+Space로 노트 선택, '}Shift와 방향키로 범위 선택, Ctrl+C로 복사, Ctrl+V로 붙여넣기, Enter 또는 F2로 편집, Enter로 저장, Shift+Enter로 줄바꿈, Escape로 취소합니다.</p>
    <div ref={tableRef} role="table" aria-label="카드 데이터" aria-describedby={helpId}
      aria-rowcount={visibleRows.length + 1} aria-colcount={columns.length + (onRows ? 1 : 0)} onKeyDown={navigate}
      onKeyDownCapture={(event) => {
        if (!onRows || event.key !== ' ' || !(event.ctrlKey || event.metaKey) || event.nativeEvent.isComposing) return
        if (!(event.target instanceof HTMLElement) || !event.target.matches('[data-edit]')) return
        event.preventDefault()
        event.stopPropagation()
        if (!busy && !event.repeat) toggleRow(focused, event.shiftKey)
      }}
      onCopy={(event) => {
        const cell = clipboardCell(event.target)
        if (!cell) return
        event.preventDefault()
        event.clipboardData.setData('text/plain', copyRange(noteType, visibleRows, selection ?? cellRange(cell, cell)))
      }}
      onPaste={(event) => {
        const cell = clipboardCell(event.target)
        if (!onPasteRange || !cell) return
        const text = event.clipboardData.getData('text/plain')
        if (!text) return
        event.preventDefault()
        const rows = pasteRows(text, visibleRows, selection?.top ?? cell.position)
        onPasteRange({ text, rows, column: selection?.left ?? cell.column, allow_append: !filtered })
      }}
      onMouseDownCapture={(event) => {
        if (event.button !== 0 || !clipboardCell(event.target)) return
        if (event.shiftKey) event.preventDefault()
        else setAnchor(null)
      }}
      onClickCapture={(event) => {
        if (!event.shiftKey) return
        const cell = clipboardCell(event.target)
        if (!cell) return
        event.preventDefault()
        event.stopPropagation()
        focusCell(cell.position, cell.column, true)
      }}
      onFocusCapture={(event) => {
        const cell = event.target.closest<HTMLElement>('[data-column]')
        if (!cell) return
        const row = Number(cell.dataset.row)
        const column = Number(cell.dataset.column)
        if (event.target instanceof HTMLTextAreaElement) setAnchor(null)
        if (row !== active.row || column !== active.column) {
          setAnchor(null)
          setActive({ row, column })
        }
      }}
      className="min-h-0 min-w-0 scroll-pt-12 overflow-auto [overflow-anchor:none]">
      <div role="rowgroup" style={{ minWidth: minimumWidth }}>
        <div role="row" aria-rowindex={1} className="sticky top-0 z-10 grid divide-x divide-slate-200/60 border-b border-slate-100 bg-slate-50" style={{ gridTemplateColumns: template }}>
          {onRows && <div role="columnheader" className="sticky left-0 bg-slate-50">
            <label className="grid h-full cursor-pointer place-items-center">
              <input type="checkbox" aria-label={filtered ? '검색 결과 노트 전체 선택' : '노트 전체 선택'}
                ref={input => { if (input) input.indeterminate = checked.size > 0 && !allChecked }}
                checked={allChecked} disabled={busy || !visibleRows.length} className="size-4 accent-indigo-600"
                onChange={() => {
                  checkAnchor.current = null
                  setChecked(allChecked ? new Set() : new Set(visibleRows))
                }} />
            </label>
          </div>}
          {noteType.fields.map((field) => <div role="columnheader" key={field.order} className="min-w-0 whitespace-nowrap px-4 py-3 text-xs font-bold text-slate-600">{field.name}</div>)}
        </div>
        <div role="presentation" className="relative" style={{ height: offsets?.[visibleRows.length] }}>
          {positions.map((position) => {
            const row = visibleRows[position]
            const info = noteDetails(noteType, row)
            return <div role="row" key={row} aria-rowindex={position + 2} data-position={position}
              className={`grid divide-x divide-slate-100 border-b border-slate-100 ${checked.has(row) ? 'bg-indigo-50' : 'hover:bg-indigo-50/30'} ${offsets ? 'absolute inset-x-0' : ''}`}
              style={{ gridTemplateColumns: template, top: offsets?.[position] }}>
              {onRows && <div role="cell" className="sticky left-0 bg-white">
                <label className="grid h-full cursor-pointer place-items-center" title={[info, 'Shift + 클릭으로 여러 노트 선택'].filter(Boolean).join('\n')}>
                  <input type="checkbox" data-row-check aria-label={`노트 ${row + 1} 선택`} aria-description={info || undefined} className="size-4 accent-indigo-600"
                    tabIndex={focused === position ? 0 : -1} checked={checked.has(row)} disabled={busy}
                    onFocus={() => { setAnchor(null); setActive({ row, column: 0 }) }}
                    onChange={(event) => toggleRow(position, event.nativeEvent instanceof MouseEvent && event.nativeEvent.shiftKey)} />
                </label>
              </div>}
              {noteType.fields.map((field, column) => {
                const selected = selection && position >= selection.top && position <= selection.bottom && column >= selection.left && column <= selection.right
                return <div role="cell" key={field.order} data-row={row} data-column={column}
                  aria-description={selected ? '범위 선택됨' : undefined}
                  className={`min-w-0 px-2 py-2 text-sm text-slate-600 ${selected ? 'bg-indigo-50 ring-1 ring-inset ring-indigo-400' : 'focus-within:ring-1 focus-within:ring-inset focus-within:ring-indigo-400'}`}>
                  <DataValue edits={edits} row={row} fieldOrder={field.order} fieldName={field.name}
                    value={noteType.notes[row][field.order]} search={search} active={focused === position && column === focusColumn}
                    onUpdate={onUpdate} />
                </div>
              })}
            </div>
          })}
        </div>
      </div>
      {filtered && visibleRows.length === 0 && <div className="px-6 py-16 text-center">
        <p className="text-sm text-slate-500">{filters.length ? '조건에 맞는 노트가 없습니다.' : `‘${query.trim()}’이 들어간 노트가 없습니다.`}</p>
        <button type="button" onClick={() => { changeQuery(''); setFilters([]); searchRef.current?.focus() }} className="mt-3 text-sm font-semibold text-indigo-600">전체 노트 보기</button>
      </div>}
    </div>
  </section>
}

function navigateTools(event: ReactKeyboardEvent<HTMLDivElement>) {
  if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  const tools = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>(':scope > button:enabled'))
  const current = tools.indexOf(event.target as HTMLButtonElement)
  if (current === -1) return
  event.preventDefault()
  if (event.key === 'Home') tools[0].focus()
  else if (event.key === 'End') tools[tools.length - 1].focus()
  else tools[(current + (event.key === 'ArrowRight' ? 1 : -1) + tools.length) % tools.length].focus()
}

function AppendNotes({ onPasteRange, close }: { onPasteRange: (input: PasteInput) => void; close: () => void }) {
  return <textarea autoFocus rows={1} aria-label="표를 새 노트로 붙여넣기" placeholder="여기서 Ctrl+V · Esc로 닫기"
    className="h-10 w-full resize-none rounded-lg border border-indigo-300 px-3 py-2 text-sm leading-5 text-slate-700 outline-indigo-600"
    readOnly onPaste={(event) => {
      const text = event.clipboardData.getData('text/plain')
      if (!text) return
      event.preventDefault()
      close()
      onPasteRange({ text, rows: [], column: 0, allow_append: true })
    }} onKeyDown={(event) => { if (event.key === 'Escape') close() }} />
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

  const chips = media.map((item, index) => <MediaChip key={index} {...item} active={active}>
    {highlightText(item.filename, search)}
  </MediaChip>)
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

