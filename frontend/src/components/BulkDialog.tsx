import { useEffect, useMemo, useState } from 'react'
import { ArrowLeft, ClipboardPaste, FileSpreadsheet, FolderTree, Replace, X } from 'lucide-react'
import { api, type BulkInput, type BulkPreview, type NoteType, type PasteInput, type TablePreview, type ToolInput, type ToolRequest } from '../api'
import { Dialog } from './Dialog'
import { ToolSetup } from './ToolSetup'

export type BulkSource = { path: string; table: TablePreview } | { paste: PasteInput } | { tool: ToolInput }
type TableInput = Extract<BulkInput, { path: string }>
type TableSetup = { table: TablePreview; input: TableInput }

const button = 'rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-45'
const primary = 'rounded-xl bg-indigo-600 px-4 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-45'
const select = 'min-w-0 max-w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-sm outline-indigo-500 disabled:bg-slate-50'
const check = 'size-4 shrink-0 accent-indigo-600'
const cell = 'px-3 py-2 text-left font-normal'
const isLinked = (table: TablePreview) => table.sheet_names.includes('__anki_helper_v1')
const toggle = (values: number[], n: number) => values.includes(n) ? values.filter((v) => v !== n) : [...values, n]
const signed = (value: number) => (value > 0 ? '+' : '') + value.toLocaleString()

function setupTable(path: string, table: TablePreview, type: NoteType, header?: boolean): TableSetup {
  const normalize = (value: string) => value.trim().normalize('NFC').toLowerCase()
  const headings = new Map<string, number>()
  table.sample_rows[0]?.forEach((name, index) => {
    const key = normalize(name)
    // Repeated headings must be selected explicitly.
    headings.set(key, headings.has(key) ? -1 : index)
  })
  const linked = isLinked(table)
  const hasHeader = linked || (header ?? type.fields.some((f) => headings.has(normalize(f.name))))
  const mapping: Record<number, number> = {}
  if (!linked) {
    for (const { name, order } of type.fields) {
      const col = hasHeader ? headings.get(normalize(name)) : order
      if (col != null && col >= 0 && col < table.column_count) mapping[order] = col
    }
  }
  return {
    table,
    input: {
      path, source_revision: table.source_revision ?? '', sheet_name: table.selected_sheet,
      first_row_is_header: hasHeader, mapping, keys: linked || mapping[0] != null ? [0] : [],
      fill_only: [], allow_add: true, allow_update: true, clear_blanks: false,
    },
  }
}

function mappingError({ table, input }: TableSetup) {
  if (!input.source_revision) return '원본을 다시 열어 주세요.'
  if (!table.column_count || table.row_count <= Number(input.first_row_is_header)) return '가져올 데이터 행이 없습니다.'
  if (!input.allow_add && !input.allow_update) return '노트 추가 또는 수정을 선택해 주세요.'
  if (!input.keys.length) return '기존 노트와 비교할 기준 필드를 선택해 주세요.'
  const columns = Object.values(input.mapping)
  if (new Set(columns).size !== columns.length) return '같은 열이 여러 필드에 연결되어 있습니다. 연결할 열을 다시 선택해 주세요.'
  return ''
}

function Mapping({ setup, noteType, onChange, onSheet }: {
  setup: TableSetup
  noteType: NoteType
  onChange: (next: TableSetup) => void
  onSheet: (sheet: string) => void
}) {
  const { input, table } = setup
  const { keys, fill_only, first_row_is_header: header } = input
  const linked = isLinked(table)
  const update = (patch: Partial<TableInput>) => onChange({ table, input: { ...input, ...patch } })
  function map(order: number, value: string) {
    const mapping = { ...input.mapping }
    if (value === '') {
      delete mapping[order]
      update({ mapping, keys: keys.filter((n) => n !== order), fill_only: fill_only.filter((n) => n !== order) })
    } else {
      mapping[order] = Number(value)
      update({ mapping })
    }
  }
  const sample = table.sample_rows[Number(header)]
  const columns = Array.from({ length: table.column_count }, (_, index) =>
    [`${index + 1}열`, header && table.sample_rows[0]?.[index], sample?.[index]?.slice(0, 30)].filter(Boolean).join(' · '))
  return <div className="space-y-4">
    {linked
      ? <p className="rounded-xl bg-indigo-50 p-3 text-indigo-900">GUID로 노트를 찾고 내보낸 뒤 바뀐 필드만 반영합니다. 양쪽에서 같은 필드를 다르게 수정한 행은 건너뜁니다. 새 행은 GUID를 비우고 첫 필드에 고유한 값을 적어 주세요.</p>
      : <>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          {table.sheet_names.length > 1 && <label className="flex min-w-0 items-center gap-2 whitespace-nowrap">시트
            <select className={select} value={table.selected_sheet} onChange={(event) => onSheet(event.target.value)}>
              {table.sheet_names.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>}
          <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={header}
            onChange={() => onChange(setupTable(input.path, table, noteType, !header))} />
            첫 행을 열 이름으로 사용
          </label>
          <span className="text-xs text-slate-500">{Math.max(0, table.row_count - Number(header))}행 · {table.column_count}열</span>
        </div>
        <p className="text-slate-600">기준 필드가 모두 일치하는 노트를 찾습니다. 같은 기준이 여러 번 나오면 해당 행을 건너뜁니다. 연결하지 않은 필드는 그대로 둡니다.</p>
      </>}
    <div className="overflow-x-auto rounded-xl border border-slate-200">
      <table className="w-full min-w-[460px] table-fixed text-left text-sm" aria-label="필드 연결">
        <thead className="bg-slate-50 text-xs text-slate-600"><tr>
          {!linked && <th className={cell + ' w-16 text-center'}>기준</th>}
          <th className={cell + ' w-1/4'}>현재 필드</th>
          <th className={cell}>{linked ? '첫 행 미리보기' : '가져올 열 · 첫 값'}</th>
          <th className={cell + ' w-28 text-center'}>빈칸만 채우기</th>
        </tr></thead>
        <tbody>{noteType.fields.map(({ order, name }) => {
          const source = linked ? table.sample_rows[0]?.indexOf(name) : input.mapping[order]
          const key = !linked && keys.includes(order)
          return <tr key={order} className="border-t border-slate-100">
            {!linked && <td className={cell + ' text-center'}>
              <input type="checkbox" className={check} checked={key} disabled={source == null} aria-label={name + ' 기준'}
                onChange={() => update({ keys: toggle(keys, order), fill_only: fill_only.filter((n) => n !== order) })} />
            </td>}
            <th scope="row" className={cell + ' break-words'}>{name}</th>
            <td className={cell}>
              {linked
                ? <span className="block truncate">{sample?.[source] || '—'}</span>
                : <select aria-label={name + ' 가져올 열'} className={select + ' w-full'} value={source ?? ''} onChange={(event) => map(order, event.target.value)}>
                  <option value="">가져오지 않음</option>
                  {columns.map((label, index) => <option key={index} value={index}>{label}</option>)}
                </select>}
            </td>
            <td className={cell + ' text-center'}>
              <input type="checkbox" className={check} checked={fill_only.includes(order)} aria-label={name + ' 빈칸만 채우기'}
                disabled={source == null || key || !input.allow_update} onChange={() => update({ fill_only: toggle(fill_only, order) })} />
            </td>
          </tr>
        })}</tbody>
      </table>
    </div>
    <div className="flex flex-wrap gap-x-6 gap-y-2">
      <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={input.allow_add}
        onChange={() => update({ allow_add: !input.allow_add })} />새 노트 추가</label>
      <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={input.allow_update}
        onChange={() => update({ allow_update: !input.allow_update, clear_blanks: false, fill_only: [] })} />기존 노트 수정</label>
      <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={input.clear_blanks} disabled={!input.allow_update}
        onChange={() => update({ clear_blanks: !input.clear_blanks })} />표가 빈칸이면 기존 값 지우기</label>
    </div>
    <p className="text-xs text-slate-600">표에 없는 기존 노트는 유지합니다. 시트나 첫 행 설정을 바꾸면 열 연결과 적용 옵션이 초기화됩니다.</p>
  </div>
}

const filters = { all: '전체', add: '추가', update: '수정', same: '변경 없음', skip: '건너뜀' }
const pageSize = 25

export function Changes({ preview, tool }: { preview: BulkPreview; tool: boolean }) {
  const [filter, setFilter] = useState<keyof typeof filters>(tool && preview.updated ? 'update' : 'all')
  const [page, setPage] = useState(0)
  const counts = { all: preview.total, add: preview.added, update: preview.updated, same: preview.unchanged, skip: preview.skipped }
  const rows = useMemo(() => filter === 'all' ? preview.changes : preview.changes.filter((c) => c.status === filter), [filter, preview])
  const pages = Math.ceil(rows.length / pageSize)
  return <>
    <div className="flex flex-wrap items-center gap-1.5">
      {(Object.keys(filters) as (keyof typeof filters)[]).map((key) =>
        <button key={key} aria-pressed={filter === key} disabled={!counts[key]} onClick={() => { setFilter(key); setPage(0) }}
          className="rounded-lg border px-2.5 py-1.5 text-xs aria-pressed:border-indigo-600 aria-pressed:bg-indigo-50 aria-pressed:text-indigo-900 aria-pressed:underline aria-pressed:underline-offset-4 disabled:opacity-50">
          {filters[key]} {counts[key].toLocaleString()}
        </button>)}
      {pages > 1 && <div className="ml-auto flex items-center gap-2 text-xs">
        <button className={button} onClick={() => setPage(page - 1)} disabled={!page}>이전</button>
        <span aria-live="polite">{page + 1} / {pages}</span>
        <button className={button} onClick={() => setPage(page + 1)} disabled={page + 1 === pages}>다음</button>
      </div>}
    </div>
    <div className="overflow-x-auto rounded-xl border border-slate-200">
      <table className="w-full min-w-[460px] table-fixed text-left text-sm" aria-label="변경 전후 비교">
        <thead className="bg-slate-50 text-xs text-slate-600"><tr>
          <th className={cell + ' w-1/5'}>원본 행 · 상태</th>
          <th className={cell + ' w-1/5'}>필드</th>
          <th className={cell}>기존 내용</th>
          <th className={cell}>{tool ? '변경할 내용' : '가져올 내용'}</th>
        </tr></thead>
        {rows.slice(page * pageSize, (page + 1) * pageSize).map(({ row, status, reason, fields }) =>
          <tbody key={row} className="border-t border-slate-200 align-top [overflow-wrap:anywhere]">
            <tr>
              <th scope="rowgroup" rowSpan={fields.length + 1} className={cell + (status === 'skip' ? ' bg-amber-50' : ' bg-slate-50/60')}>
                {row}행 · {filters[status]}
              </th>
              {(reason || !fields.length) && <td colSpan={3} className={cell + ' text-slate-600'}>{reason || '—'}</td>}
            </tr>
            {fields.map(({ name, before, after }) => <tr key={name} className="whitespace-pre-wrap">
              <th scope="row" className={cell}>{name}</th>
              <td className={cell}>{before || <span className="text-slate-500">빈칸</span>}</td>
              <td className={cell + ' bg-indigo-50/40'}>{after || <span className="text-slate-500">빈칸</span>}</td>
            </tr>)}
          </tbody>)}
      </table>
    </div>
  </>
}

function initialTool(tool: ToolInput, item: NoteType): ToolRequest {
  const rows = tool.rows
  if (tool.kind === 'organize') return { organize: { rows, deck: '', add_tags: [], remove_tags: [] } }
  const column = item.fields.find(f => /^(뜻|의미|meaning)$/i.test(f.name))?.order ?? 0
  return { replace: { rows, column, find: '', replacement: '', mode: 'contains', case_sensitive: true } }
}

function toolWarning(request: ToolRequest) {
  if ('replace' in request) return request.replace.find ? '' : '찾을 내용을 입력하세요.'
  const { deck, add_tags, remove_tags } = request.organize
  return deck.trim() || add_tags.length || remove_tags.length ? '' : '덱 또는 태그를 지정하세요.'
}

export function BulkDialog({ noteType, source, onCancel, onApply }: {
  noteType: NoteType
  source: BulkSource
  onCancel: () => void
  onApply: (token: string) => Promise<void>
}) {
  const paste = 'paste' in source ? source.paste : null
  const tool = 'tool' in source ? source.tool : null
  const [request, setRequest] = useState(() => tool ? initialTool(tool, noteType) : null)
  const [setup, setSetup] = useState(() => 'table' in source ? setupTable(source.path, source.table, noteType) : null)
  const [input, setInput] = useState<BulkInput | ToolRequest | null>(() => paste ? { paste } : null)
  const [preview, setPreview] = useState<BulkPreview | null>(null)
  const [pending, setPending] = useState<'apply' | 'sheet' | 'preview' | null>(paste ? 'preview' : null)
  const [error, setError] = useState('')
  const title = tool ? (tool.kind === 'replace' ? '찾기·바꾸기' : '덱·태그') : paste ? '범위 붙여넣기' : '기존 덱에 표 반영'
  const Icon = tool ? (tool.kind === 'replace' ? Replace : FolderTree) : paste ? ClipboardPaste : FileSpreadsheet
  const warning = input ? '' : request ? toolWarning(request) : setup ? mappingError(setup) : ''
  const changes = preview ? preview.added + preview.updated : 0
  const decks = noteType.decks ?? []

  useEffect(() => {
    if (!input) return
    let active = true
    setError('')
    setPreview(null)
    setPending('preview')
    api.previewBulk(noteType.id, input).then((result) => {
      if (active) setPreview(result)
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : '변경 사항을 확인하지 못했습니다.')
    }).finally(() => { if (active) setPending(null) })
    return () => { active = false }
  }, [input, noteType.id])

  async function changeSheet(sheet: string) {
    if (!setup || pending) return
    setPending('sheet')
    setError('')
    try {
      const table = await api.inspectTable(setup.input.path, sheet)
      if (table.selected_sheet !== sheet) throw new Error('선택한 시트를 찾지 못했습니다. 파일을 다시 열어 주세요.')
      setSetup(setupTable(setup.input.path, table, noteType))
    } catch (err) {
      setError(err instanceof Error ? err.message : '시트를 읽지 못했습니다.')
    } finally { setPending(null) }
  }

  async function apply() {
    if (!preview || !changes || pending) return
    setPending('apply')
    setError('')
    try {
      await onApply(preview.token)
    } catch (err) {
      setError(err instanceof Error ? err.message : '변경 사항을 적용하지 못했습니다.')
      setPreview(null)
    } finally { setPending(null) }
  }

  return <Dialog label={title} onDismiss={pending === 'apply' ? undefined : onCancel}>
    <div className="flex max-h-[calc(100vh-32px)] w-full max-w-4xl flex-col overflow-hidden rounded-[22px] bg-white text-sm shadow-2xl">
      <header className="flex shrink-0 items-center gap-3 border-b px-5 py-4">
        <Icon aria-hidden className="shrink-0 text-indigo-600" size={22} />
        <div className="min-w-0 flex-1">
          <h2 className="text-lg">{title}{input && ' · 변경 미리보기'}</h2>
          <p className="truncate text-xs text-slate-600">{noteType.name} · {setup?.table.source_name ?? (paste && <>
            {paste.rows.length ? `노트 ${paste.rows[0] + 1}부터` : '새 노트로 추가'} · {noteType.fields[paste.column]?.name}
            {preview && ` · ${preview.total}행`}{preview?.width && ` × ${preview.width}열`}
          </>)}{tool && <>{({ selected: '선택한 노트', filtered: '필터 결과', all: '현재 유형 전체' })[tool.scope]} {tool.rows.length.toLocaleString()}개</>}</p>
        </div>
        <button className="rounded-lg p-2 text-slate-500 hover:bg-slate-100" onClick={onCancel} disabled={pending === 'apply'} aria-label="닫기"><X size={18} /></button>
      </header>
      <fieldset disabled={!!pending} aria-busy={!!pending} className="min-h-0 min-w-0 space-y-3 overflow-y-auto p-5">
        {error && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-amber-950">{error}</p>}
        {setup && !input && <Mapping setup={setup} noteType={noteType} onChange={(next) => { setSetup(next); setError('') }} onSheet={changeSheet} />}
        {request && !input && <ToolSetup item={noteType} request={request} onChange={setRequest} />}
        {pending === 'preview' && <p role="status">변경 사항을 비교하고 있습니다.</p>}
        {input && preview && <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p>예상 카드 {signed(preview.card_delta)}장 · 빈 카드 {signed(preview.blank_delta)}장</p>
            {preview.moved_cards != null && <p>이동할 카드 {preview.moved_cards.toLocaleString()}장</p>}
            {preview.added > 0 && decks.length > 0 && !('replace' in input || 'organize' in input) && <label className="flex min-w-0 items-center gap-2 whitespace-nowrap">새 카드의 기본 덱
              <select className={select} value={input.deck_id ?? decks[0].id} onChange={(event) => setInput({ ...input, deck_id: event.target.value })}>
                {decks.map((deck) => <option key={deck.id} value={deck.id}>{deck.name}</option>)}
              </select>
            </label>}
          </div>
          {paste && paste.rows.length > 0 && <p className="text-amber-900">붙여넣는 범위에 빈칸이 있으면 해당 셀의 기존 값이 지워집니다.</p>}
          {!!preview.created_decks?.length && <p className="break-all text-indigo-900">새로 만들 덱 · {preview.created_decks.join(', ')}</p>}
          <Changes preview={preview} tool={!!tool} />
        </>}
      </fieldset>
      <footer className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t bg-slate-50 px-5 py-3">
        <div className="mr-auto text-xs text-slate-600" role="status">
          {warning || (preview && (changes ? tool ? '수정할 노트를 모두 반영합니다. 저장 전에 Ctrl+Z로 되돌릴 수 있습니다.' : '필터와 관계없이 추가·수정 항목 전체를 작업본에 반영합니다.' : '반영할 변경이 없습니다.'))}
        </div>
        {input && (setup || request) && <button className={button} disabled={!!pending} onClick={() => { setInput(null); setError(''); setPreview(null) }}><ArrowLeft className="mr-1 inline" size={14} />{tool ? '조건 수정' : '열 연결'}</button>}
        <button className={button} disabled={pending === 'apply'} onClick={onCancel}>취소</button>
        {input
          ? error && !preview
            ? <button className={primary} disabled={!!pending} onClick={() => setInput({ ...input })}>다시 비교</button>
            : <button className={primary} disabled={!!pending || !changes} onClick={apply}>{pending === 'apply' ? '적용 중…' : `${changes.toLocaleString()}개 반영`}</button>
          : (setup || request) && <button className={primary} disabled={!!pending || !!warning} onClick={() => setInput(request ?? setup?.input ?? null)}>변경 미리보기</button>}
      </footer>
    </div>
  </Dialog>
}
