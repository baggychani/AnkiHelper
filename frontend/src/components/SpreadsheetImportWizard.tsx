import { Dialog } from './Dialog'
import { useState } from 'react'
import { open } from '@tauri-apps/plugin-dialog'
import { ArrowRightLeft, FileSpreadsheet, Sparkles, X } from 'lucide-react'
import { api, type SourceNoteType, type TableCreateOptions, type TablePreview } from '../api'

type FieldMapping = Record<number, number>

function columnLabel(index: number) {
  let name = ''
  for (let value = index + 1; value > 0; value = Math.floor((value - 1) / 26)) {
    name = String.fromCharCode(65 + (value - 1) % 26) + name
  }
  return name
}

function columnNames(preview: TablePreview, header: boolean) {
  return Array.from({ length: preview.column_count }, (_, index) =>
    (header && preview.sample_rows[0]?.[index]?.trim()) || `필드 ${index + 1}`)
}

function matchFields(names: string[], included: boolean[], type: SourceNoteType) {
  const normalize = (name: string) => name.trim().toLowerCase()
  const columns = new Map<string, number[]>()
  names.forEach((name, index) => {
    if (!included[index]) return
    const key = normalize(name)
    if (!columns.has(key)) columns.set(key, [])
    columns.get(key)!.push(index)
  })
  const mapping: FieldMapping = {}
  let needsReview = false
  for (const field of type.fields) {
    const matches = columns.get(normalize(field.name))
    if (!matches) continue
    if (matches.length === 1) mapping[matches[0]] = field.order
    else needsReview = true
  }
  return { mapping, needsReview }
}

export function SpreadsheetImportWizard({ initial, onCancel, onSheetChange, onCreate }: {
  initial: TablePreview
  onCancel: () => void
  onSheetChange: (sheet: string) => Promise<TablePreview>
  onCreate: (payload: TableCreateOptions) => Promise<void>
}) {
  const [preview, setPreview] = useState(initial)
  const [firstRowIsHeader, setFirstRowIsHeader] = useState(false)
  const [fieldNames, setFieldNames] = useState(() => columnNames(initial, false))
  const [columnIncluded, setColumnIncluded] = useState(() => Array.from({ length: initial.column_count }, () => true))
  const [deckName, setDeckName] = useState(() => initial.source_name.replace(/\.[^.]+$/, ''))
  const [noteTypeName, setNoteTypeName] = useState('기본')
  const [pending, setPending] = useState<'sheet' | 'template' | 'create' | null>(null)
  const [error, setError] = useState('')
  const [templateSourcePath, setTemplateSourcePath] = useState('')
  const [templateSourceRevision, setTemplateSourceRevision] = useState<string>()
  const [templateTypes, setTemplateTypes] = useState<SourceNoteType[]>([])
  const [templateTypeId, setTemplateTypeId] = useState('')
  const [templateMapping, setTemplateMapping] = useState<FieldMapping>({})
  const [needsReview, setNeedsReview] = useState(false)
  const [mappingOpen, setMappingOpen] = useState(false)
  const columns = Array.from({ length: preview.column_count }, (_, index) => index)
  const templateType = templateTypes.find((item) => item.id === templateTypeId)
  const shownRows = preview.sample_rows.slice(firstRowIsHeader ? 1 : 0)
  const includedColumnList = columns.filter((column) => columnIncluded[column])
  const invalidNames = !templateType && (
    includedColumnList.length === 0
    || includedColumnList.some((column) => !(fieldNames[column] ?? '').trim())
    || new Set(includedColumnList.map((column) => fieldNames[column].trim().toLowerCase())).size !== includedColumnList.length
  )
  const hasData = preview.column_count > 0 && preview.row_count > Number(firstRowIsHeader)
  const canSubmit = !pending && !mappingOpen && hasData && !!deckName.trim() && !invalidNames
    && (templateType ? !needsReview && Object.keys(templateMapping).length > 0 : !!noteTypeName.trim())
  const toggleColumn = (column: number) => setColumnIncluded((current) => current.map((included, index) => index === column ? !included : included))

  const submit = async () => {
    if (!canSubmit) return
    setPending('create')
    setError('')
    try {
      const common = {
        sheetName: preview.selected_sheet, sourceRevision: preview.source_revision, firstRowIsHeader, deckName, noteTypeName,
        frontField: 0, backField: includedColumnList.length > 1 ? 1 : 0,
      }
      await onCreate(templateType ? {
        ...common, fieldNames, templateSourcePath, templateSourceRevision, templateNoteTypeId: templateType.id, fieldMapping: templateMapping,
      } : {
        ...common, fieldNames: includedColumnList.map((column) => fieldNames[column]), includedColumns: includedColumnList,
      })
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '새 덱을 만들지 못했습니다.')
    } finally {
      setPending(null)
    }
  }

  const changeSheet = async (sheet: string) => {
    if (pending || sheet === preview.selected_sheet) return
    setPending('sheet')
    setError('')
    try {
      const next = await onSheetChange(sheet)
      if (next.selected_sheet !== sheet) throw new Error('선택한 시트를 찾지 못했습니다. 파일을 다시 열어 주세요.')
      setPreview(next)
      setFirstRowIsHeader(false)
      setFieldNames(columnNames(next, false))
      setColumnIncluded(Array.from({ length: next.column_count }, () => true))
      // Even sheets of equal width can have entirely different column orders.
      setTemplateMapping({})
      setNeedsReview(false)
      setMappingOpen(false)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '시트를 읽지 못했습니다.')
    } finally {
      setPending(null)
    }
  }

  const autoMap = (type: SourceNoteType, names = fieldNames) => {
    const result = matchFields(names, columnIncluded, type)
    setTemplateMapping(result.mapping)
    setNeedsReview(result.needsReview)
  }

  const setHeaderMode = (next: boolean) => {
    const names = columnNames(preview, next)
    setFirstRowIsHeader(next)
    setFieldNames(names)
    if (templateType) autoMap(templateType, names)
  }

  const chooseTemplateSource = async () => {
    if (pending) return
    setPending('template')
    setError('')
    try {
      const selected = await open({ multiple: false, filters: [{ name: 'Anki 패키지 또는 편집 프로젝트', extensions: ['apkg', 'zip'] }] })
      if (typeof selected !== 'string') return
      const result = await api.inspectNoteTypeSource(selected)
      const first = result.note_types[0]
      if (!first) throw new Error('선택한 파일에 사용할 수 있는 노트 유형이 없습니다.')
      setTemplateSourcePath(selected)
      setTemplateSourceRevision(result.source_revision)
      setTemplateTypes(result.note_types)
      setTemplateTypeId(first.id)
      autoMap(first)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '노트 유형을 읽지 못했습니다.')
    } finally {
      setPending(null)
    }
  }

  return <Dialog label="Excel에서 새 덱 만들기" onDismiss={pending === 'create' ? undefined : onCancel} className="fixed inset-0 flex items-center justify-center bg-slate-950/45 p-3 backdrop-blur-sm sm:p-6">
    <div className="flex max-h-[calc(100vh-24px)] w-full max-w-6xl flex-col overflow-hidden rounded-[24px] border border-white/70 bg-[#f7f8fc] shadow-2xl sm:max-h-[calc(100vh-48px)] sm:rounded-[28px]">
      <div className="flex shrink-0 items-start justify-between border-b border-slate-200/80 bg-white px-5 py-5 sm:px-7">
        <div><div className="mb-2 flex items-center gap-2 text-xs font-bold tracking-[.12em] text-indigo-500"><FileSpreadsheet size={15} /> STRUCTURED DATA</div><h2 className="text-xl font-semibold tracking-tight text-slate-900">엑셀에서 새 Anki 덱 만들기</h2></div>
        <button onClick={onCancel} disabled={pending === 'create'} className="grid h-9 w-9 place-items-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700" aria-label="가져오기 취소"><X size={19} /></button>
      </div>
      {error && <p role="alert" className="border-b border-amber-300 bg-amber-50 px-6 py-3 text-sm text-amber-950">{error}</p>}
      <fieldset disabled={!!pending} className="m-0 grid min-h-0 min-w-0 flex-1 border-0 p-0 grid-rows-[auto_minmax(0,1fr)] overflow-hidden lg:grid-cols-[minmax(0,1.3fr)_minmax(340px,.7fr)] lg:grid-rows-[minmax(0,1fr)]">
        <section className="min-w-0 overflow-hidden border-b border-slate-200/80 p-5 lg:border-b-0 lg:border-r lg:p-7">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-x-6 gap-y-3"><div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-6 gap-y-3"><div className="min-w-0"><p className="text-sm font-semibold text-slate-800">원본 데이터</p><p title={preview.source_name} className="mt-0.5 max-w-[360px] truncate text-xs text-slate-500">{preview.source_name} · {preview.row_count.toLocaleString()}행 · {preview.column_count}열</p></div>{templateType && <div className="min-w-[235px] border-l border-slate-200 pl-5"><p className="text-sm font-semibold text-slate-800">불러온 노트 유형</p><p className="mt-0.5 text-xs text-slate-500">{templateType.name} · {templateType.fields.length}개 필드 · 카드 템플릿 {templateType.template_count}개</p>{templateTypes.length > 1 && <select aria-label="불러온 노트 유형" value={templateTypeId} onChange={(event) => { const next = templateTypes.find((item) => item.id === event.target.value); setTemplateTypeId(event.target.value); if (next) autoMap(next) }} className="mt-2 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 outline-none focus:border-indigo-400">{templateTypes.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}</div>}</div>{preview.sheet_names.length > 1 && <label className="shrink-0 text-xs font-semibold text-slate-500">시트 <select value={preview.selected_sheet} disabled={!!pending} onChange={(event) => void changeSheet(event.target.value)} className="ml-2 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-sm font-medium text-slate-700 outline-none focus:border-indigo-400">{preview.sheet_names.map((sheet) => <option key={sheet} value={sheet}>{sheet}</option>)}</select></label>}</div>
          <label className="mb-4 flex cursor-pointer items-center gap-3 rounded-xl border border-indigo-100 bg-indigo-50/70 px-4 py-3 text-sm text-slate-700 transition hover:border-indigo-200"><input type="checkbox" checked={firstRowIsHeader} onChange={(event) => setHeaderMode(event.target.checked)} className="h-4 w-4 accent-indigo-600" /><span><b className="font-semibold">첫 행을 필드명 후보로 사용</b><span className="ml-1.5 text-slate-500">{templateType ? '변경하면 이름이 일치하는 열을 다시 연결합니다.' : '아래에서 언제든 직접 수정할 수 있습니다.'}</span></span></label>
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white"><div className="overflow-x-auto"><table className="min-w-full border-collapse text-left text-xs"><thead className="bg-slate-50 text-slate-400"><tr>{columns.map((index) => <th key={index} className={`min-w-[120px] border-b border-slate-200 px-3 py-2.5 font-semibold transition ${!templateType && !columnIncluded[index] ? 'text-slate-300 line-through decoration-slate-300' : ''}`}>열 {columnLabel(index)}</th>)}</tr></thead><tbody>{shownRows.length ? shownRows.slice(0, 10).map((row, rowIndex) => <tr key={rowIndex} className="border-b border-slate-100 last:border-0">{columns.map((column) => <td key={column} className={`max-w-[210px] truncate px-3 py-2.5 transition ${!templateType && !columnIncluded[column] ? 'text-slate-300' : 'text-slate-600'}`} title={row[column] ?? ''}>{row[column] || <span className="text-slate-300">—</span>}</td>)}</tr>) : <tr><td colSpan={Math.max(columns.length, 1)} className="px-4 py-8 text-center text-slate-400">표시할 데이터 행이 없습니다.</td></tr>}</tbody></table></div></div>
          <p className="mt-3 text-xs leading-5 text-slate-400">미리보기는 처음 10행만 표시합니다. 빈 행은 새 덱을 만들 때 제외됩니다.{preview.omitted_empty_columns > 0 && ` 완전히 빈 열 ${preview.omitted_empty_columns}개는 건너뛰며, 필요하면 가져온 뒤 필드 관리에서 추가할 수 있습니다.`}</p>
        </section>
        <section className="min-h-0 overflow-y-auto p-5 lg:p-7">
          <div className="mb-5 flex items-center gap-2"><span className="grid h-7 w-7 place-items-center rounded-lg bg-indigo-600 text-xs font-bold text-white">1</span><h3 className="font-semibold text-slate-800">덱과 필드 확인</h3></div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2"><label className="text-xs font-semibold text-slate-500">덱 이름<input value={deckName} onChange={(event) => setDeckName(event.target.value)} className="mt-1.5 w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm font-medium text-slate-800 outline-none transition focus:border-indigo-400 focus:ring-4 focus:ring-indigo-100" /></label>{!templateType && <label className="text-xs font-semibold text-slate-500">새 노트 유형 이름<input value={noteTypeName} onChange={(event) => setNoteTypeName(event.target.value)} className="mt-1.5 w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm font-medium text-slate-800 outline-none transition focus:border-indigo-400 focus:ring-4 focus:ring-indigo-100" /></label>}</div>
          <div className="mt-4 rounded-xl border border-slate-200 bg-white p-3">{templateType ? <button type="button" onClick={() => setMappingOpen(true)} disabled={!preview.column_count} className="flex w-full items-center justify-between text-left"><span><b className="block text-sm text-slate-800">엑셀 열 연결</b><small className="mt-0.5 block text-xs text-slate-500">{Object.keys(templateMapping).length}개 필드 연결됨</small></span><ArrowRightLeft size={18} className="text-indigo-500" /></button> : <div className="flex items-center justify-between gap-3"><div><p className="text-sm font-semibold text-slate-800">기존 노트 유형 사용 <span className="font-normal text-slate-400">(선택)</span></p></div><button type="button" onClick={() => void chooseTemplateSource()} disabled={!!pending} className="shrink-0 rounded-lg border border-indigo-200 px-3 py-2 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-50 disabled:opacity-50">{pending === 'template' ? '불러오는 중…' : '노트 유형 불러오기'}</button></div>}</div>
          {pending === 'sheet' && <p role="status" className="mt-2 text-xs text-slate-600">시트를 불러오는 중…</p>}
          {!pending && !hasData && <p role="status" className="mt-2 text-xs text-slate-600">이 시트에 가져올 데이터가 없습니다.</p>}
          {templateType && hasData && needsReview && <p role="alert" className="mt-2 text-xs leading-5 text-amber-900">같은 이름의 열은 자동으로 연결하지 않았습니다. 엑셀 열 연결에서 사용할 열을 확인해 주세요.</p>}
          {templateType && hasData && !needsReview && !Object.keys(templateMapping).length && <p className="mt-2 text-xs leading-5 text-slate-600">이 시트에서 사용할 열을 연결해 주세요.</p>}
          <div className="mt-5"><div className="mb-2 flex items-center justify-between"><p className="text-xs font-semibold text-slate-500">{templateType ? '엑셀 열' : 'Anki 필드명'}</p>{!templateType && <p className="text-[11px] font-medium text-slate-400">{includedColumnList.length} / {columns.length}개 열 사용</p>}</div><div className="space-y-2">{columns.map((column) => { const included = templateType ? templateMapping[column] !== undefined : columnIncluded[column]; return <div key={column} className={`flex items-center gap-3 rounded-xl border px-3 py-2 transition ${included ? 'border-slate-200 bg-white' : 'border-slate-200 bg-slate-50'}`}>{!templateType && <button type="button" role="switch" aria-checked={included} aria-label={included ? `열 ${columnLabel(column)} 사용함, 클릭하면 제외` : `열 ${columnLabel(column)} 사용 안 함, 클릭하면 포함`} onClick={() => toggleColumn(column)} className={`inline-flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition-colors duration-200 ${included ? 'bg-indigo-600' : 'bg-slate-200'}`}><span className={`block h-4 w-4 rounded-full bg-white shadow-sm transition-transform duration-200 ease-[cubic-bezier(.22,1,.36,1)] ${included ? 'translate-x-4' : 'translate-x-0'}`} /></button>}<span className={`w-8 shrink-0 text-center text-xs font-bold transition ${included ? 'text-indigo-500' : 'text-slate-300'}`}>{columnLabel(column)}</span>{templateType ? <span className="min-w-0 flex-1 py-2.5 text-sm font-medium text-slate-600">{fieldNames[column] || `열 ${column + 1}`}<small className="ml-2 text-xs text-slate-500">{included ? `→ ${templateType.fields[templateMapping[column]]?.name}` : '미연결'}</small></span> : <input value={fieldNames[column] ?? ''} disabled={!included} onChange={(event) => setFieldNames((names) => names.map((name, index) => index === column ? event.target.value : name))} placeholder={included ? `필드 ${column + 1}` : '이 열은 사용하지 않습니다'} className={`min-w-0 flex-1 bg-transparent py-2.5 text-sm font-medium outline-none transition ${included ? 'text-slate-800' : 'text-slate-300 placeholder:text-slate-300'}`} />}</div> })}</div>{!templateType && invalidNames && <p className="mt-2 text-xs font-medium text-rose-600">{includedColumnList.length === 0 ? '하나 이상의 열을 사용으로 설정해 주세요.' : '비어 있거나 중복된 필드명이 있습니다.'}</p>}</div>
        </section>
      </fieldset>
      <div className="flex shrink-0 items-center justify-between border-t border-slate-200/80 bg-white px-5 py-4 sm:px-7"><p className="hidden text-xs text-slate-400 sm:block">저장 위치는 다음 단계에서 선택합니다.</p><div className="ml-auto flex gap-2"><button onClick={onCancel} disabled={pending === 'create'} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600 transition hover:bg-slate-50">취소</button><button disabled={!canSubmit} onClick={() => void submit()} className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-indigo-500/20 transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"><Sparkles size={16} />{pending === 'create' ? '만드는 중…' : '새 덱 초안 만들기'}</button></div></div>
    </div>
    {templateType && mappingOpen && (
      <TemplateFieldMappingModal
        columns={columns}
        names={fieldNames}
        destination={templateType}
        initialMapping={templateMapping}
        onCancel={() => setMappingOpen(false)}
        onDone={(mapping) => {
          setTemplateMapping(mapping)
          setNeedsReview(false)
          setMappingOpen(false)
        }}
      />
    )}
  </Dialog>
}

function TemplateFieldMappingModal({ columns, names, destination, initialMapping, onCancel, onDone }: {
  columns: number[]
  names: string[]
  destination: SourceNoteType
  initialMapping: FieldMapping
  onCancel: () => void
  onDone: (mapping: FieldMapping) => void
}) {
  const [mapping, setMapping] = useState(initialMapping)
  const [activeColumn, setActiveColumn] = useState<number | null>(null)
  const linkedTargets = new Set(Object.values(mapping))
  const selectColumn = (column: number) => {
    setActiveColumn(column)
    if (mapping[column] !== undefined) {
      const next = { ...mapping }
      delete next[column]
      setMapping(next)
    }
  }
  const connectField = (field: number) => {
    if (activeColumn === null || linkedTargets.has(field)) return
    setMapping({ ...mapping, [activeColumn]: field })
    setActiveColumn(null)
  }
  const anchor = (index: number) => 24 + index * 56

  return <Dialog label="엑셀 열 연결" onDismiss={onCancel}>
    <div className="flex max-h-[calc(100vh-32px)] w-full max-w-3xl flex-col overflow-hidden rounded-[22px] border border-white/70 bg-white shadow-2xl">
      <div className="flex shrink-0 items-start justify-between border-b border-slate-100 p-6">
        <div>
          <h3 className="text-lg font-semibold text-slate-900">엑셀 열 연결</h3>
          <p className="mt-1 text-sm text-slate-500">왼쪽 열을 선택한 뒤 오른쪽 필드를 누르세요. 연결된 열을 누르면 연결이 해제됩니다.</p>
          <p className="mt-1 text-xs text-slate-500">연결한 열만 가져옵니다. 필드마다 열을 하나씩 연결할 수 있습니다.</p>
        </div>
        <button onClick={onCancel} className="grid h-9 w-9 place-items-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700" aria-label="연결 취소"><X size={19} /></button>
      </div>
      <div className="min-h-0 overflow-y-auto p-6">
        <div className="relative grid grid-cols-[minmax(0,1fr)_72px_minmax(0,1fr)] gap-3">
          <div className="space-y-2">
            {columns.map((column) => {
              const linked = mapping[column] !== undefined
              const status = linked ? `${destination.fields[mapping[column]]?.name}에 연결됨` : activeColumn === column ? '선택됨' : '미연결'
              return <button key={column} type="button" onClick={() => selectColumn(column)} aria-pressed={activeColumn === column}
                aria-label={`열 ${columnLabel(column)} · ${names[column]}, ${status}`}
                className={`flex h-12 w-full items-center justify-between gap-2 rounded-xl border px-3 text-left text-sm font-semibold ${activeColumn === column ? 'border-indigo-400 bg-indigo-50 text-indigo-700' : linked ? 'border-indigo-200 bg-indigo-50 text-indigo-900' : 'border-slate-200 bg-white text-slate-700'}`}>
                <span className="truncate">열 {columnLabel(column)} · {names[column]}</span>
                <span className="shrink-0 text-xs">{linked ? '연결됨' : activeColumn === column ? '선택됨' : '미연결'}</span>
              </button>
            })}
          </div>
          <div className="relative">
            <svg aria-hidden className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 72 ${Math.max(columns.length, destination.fields.length) * 56 - 8}`} preserveAspectRatio="none">
              {Object.entries(mapping).map(([source, target]) => {
                const start = anchor(Number(source))
                const end = anchor(target)
                return <path key={source} d={`M 0 ${start} C 36 ${start}, 36 ${end}, 72 ${end}`} fill="none" stroke="#6366f1" strokeWidth="2.5" />
              })}
            </svg>
          </div>
          <div className="space-y-2">
            {destination.fields.map((field) => {
              const taken = linkedTargets.has(field.order)
              return <button key={field.order} type="button" onClick={() => connectField(field.order)} disabled={taken || activeColumn === null}
                aria-label={taken ? `${field.name} 연결됨` : field.name}
                className={`flex h-12 w-full items-center justify-between gap-2 rounded-xl border px-3 text-left text-sm font-semibold ${taken ? 'border-indigo-200 bg-indigo-50 text-indigo-900' : activeColumn !== null ? 'border-indigo-300 bg-white text-indigo-700' : 'border-slate-200 bg-white text-slate-700'}`}>
                <span className="truncate">{field.name}</span>
                {taken && <span className="shrink-0 text-xs">연결됨</span>}
              </button>
            })}
          </div>
        </div>
      </div>
      <div className="flex shrink-0 justify-end gap-2 border-t border-slate-100 p-5">
        <button onClick={onCancel} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600">취소</button>
        <button onClick={() => onDone(mapping)} className="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white">완료</button>
      </div>
    </div>
  </Dialog>
}

