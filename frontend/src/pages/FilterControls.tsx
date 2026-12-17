import { useId, useMemo, useRef, useState } from 'react'
import { ListFilter, X } from 'lucide-react'
import type { NoteType } from '../api'

const labels = {
  contains: '포함',
  exact: '정확히 일치',
  prefix: '시작 문자',
  empty: '비어 있음',
  filled: '비어 있지 않음',
}

export type ColumnFilter = {
  column: number | 'tags' | 'row_decks'
  operator: keyof typeof labels
  value: string
}

const control = 'h-9 min-w-0 rounded-lg border border-slate-200 bg-white px-2 text-sm text-slate-800 focus-visible:outline-indigo-600'

export function FilterControls({ noteType, filters, onChange }: {
  noteType: NoteType
  filters: ColumnFilter[]
  onChange: (filters: ColumnFilter[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [column, setColumn] = useState<ColumnFilter['column']>(0)
  const [operator, setOperator] = useState<ColumnFilter['operator']>('contains')
  const [value, setValue] = useState('')
  const trigger = useRef<HTMLButtonElement>(null)
  const listId = useId()
  const options = useMemo(() => {
    if (!open || typeof column === 'number') return []
    if (column === 'row_decks') return noteType.decks?.map(deck => deck.name) ?? []
    return [...new Set(noteType.tags?.flat())].sort()
  }, [column, noteType.decks, noteType.tags, open])
  // Avoid mounting an option per tag for large collections. Typed text remains unrestricted.
  const suggestions = useMemo(() => {
    const prefix = value.toLowerCase()
    return options.filter(option => option.toLowerCase().includes(prefix)).slice(0, 100)
  }, [options, value])
  const needsValue = operator !== 'empty' && operator !== 'filled'
  const close = () => {
    setOpen(false)
    setValue('')
    trigger.current?.focus()
  }
  const fieldName = (field: ColumnFilter['column']) => field === 'tags' ? '태그' : field === 'row_decks' ? '덱' : noteType.fields[field].name
  return <>
    <button type="button" ref={trigger} aria-expanded={open} onClick={() => open ? close() : setOpen(true)}
      className="inline-flex h-10 items-center gap-1.5 rounded-xl border border-slate-200 px-3 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-indigo-600">
      <ListFilter size={16} aria-hidden />열 필터
    </button>
    {filters.length > 0 && <div className="flex max-h-24 w-full flex-wrap items-center gap-2 overflow-auto text-xs">
      {filters.map(({ column, operator, value }, index) => {
        const name = [fieldName(column), labels[operator], value].filter(Boolean).join(' · ')
        return <button key={JSON.stringify([column, operator, value])} type="button" aria-label={`${name} 필터 해제`} title={name}
          onClick={() => onChange(filters.filter((_, i) => i !== index))}
          className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1.5 text-indigo-800 hover:bg-indigo-100">
          <span className="max-w-64 truncate">{name}</span><X size={13} aria-hidden />
        </button>
      })}
      <button type="button" className="px-1 text-slate-600 underline" onClick={() => onChange([])}>필터 전체 해제</button>
    </div>}
    {open && <form aria-label="열 필터 추가" className="flex w-full flex-wrap items-center gap-2 rounded-xl bg-slate-50 p-2"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.nativeEvent.isComposing) {
          event.preventDefault()
          close()
        }
      }}
      onSubmit={event => {
        event.preventDefault()
        if (needsValue && !value) return
        const next = { column, operator, value: needsValue ? value : '' }
        if (!filters.some(f => f.column === column && f.operator === operator && f.value === next.value)) onChange([...filters, next])
        close()
      }}>
      <select autoFocus aria-label="필터 열" value={column} className={`${control} max-w-52`} onChange={event => {
        const field = event.target.value
        setColumn(field === 'tags' || field === 'row_decks' ? field : Number(field))
        setValue('')
      }}>
        <optgroup label="필드">{noteType.fields.map(field => <option key={field.order} value={field.order}>{field.name}</option>)}</optgroup>
        <optgroup label="노트 정보">
          <option value="tags">태그</option>
          <option value="row_decks">덱</option>
        </optgroup>
      </select>
      <select aria-label="필터 조건" value={operator} className={control}
        onChange={event => setOperator(event.target.value as ColumnFilter['operator'])}>
        {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      {needsValue && <input aria-label="필터 값" placeholder={operator === 'exact' ? '대소문자와 발음 부호 구분' : '찾을 내용'}
        className={`${control} flex-1 basis-48`} value={value} list={options.length ? listId : undefined}
        onChange={event => setValue(event.target.value)} />}
      {needsValue && options.length > 0 && <datalist id={listId}>{suggestions.map(option => <option key={option} value={option} />)}</datalist>}
      <button type="submit" disabled={needsValue && !value} className="h-9 rounded-lg bg-indigo-600 px-3 text-sm text-white disabled:opacity-40">필터 적용</button>
      <button type="button" className={control} onClick={close}>취소</button>
    </form>}
  </>
}
