import { useEffect, useState, type PointerEvent } from 'react'
import { ArrowRightLeft, ChevronDown, ChevronUp, GripVertical, Trash2 } from 'lucide-react'
import type { Field, NoteType } from '../api'
import { MediaChip } from '../components/MediaChip'
import { splitCellContent } from './cellContent'

function FieldSample({ value = '' }: { value?: string }) {
  const { text, media } = splitCellContent(value)
  if (!media.length) return <div className="truncate" title={value}>{value || '—'}</div>
  return <div className="flex min-w-0 flex-wrap items-center gap-1">
    {text && <span className="truncate" title={text}>{text}</span>}
    {media.map((item, index) => <MediaChip key={index} {...item} />)}
  </div>
}

type Props = {
  noteType: NoteType
  onRename: (order: number, name: string) => Promise<void>
  onReorder: (order: number, newOrder: number) => Promise<void>
  onMove: (field: Field) => void
  onDelete: (field: Field) => void
}

type Drag = { pointer: number; from: number; over: number | null }

// Captured pointer events stay on the grip, even over another row or outside the table.
function dropOrder(event: PointerEvent<HTMLSpanElement>) {
  const row = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLTableRowElement>('tr[data-order]')
  return row && row.parentElement === event.currentTarget.closest('tbody') ? Number(row.dataset.order) : null
}

const arrow = 'rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-slate-800 disabled:opacity-20'

export function FieldTable({ noteType, onRename, onReorder, onMove, onDelete }: Props) {
  const [drag, setDrag] = useState<Drag | null>(null)
  const dragging = drag !== null
  useEffect(() => {
    if (!dragging) return
    const cancel = () => setDrag(null)
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') cancel() }
    window.addEventListener('keydown', escape)
    window.addEventListener('blur', cancel)
    return () => {
      window.removeEventListener('keydown', escape)
      window.removeEventListener('blur', cancel)
    }
  }, [dragging])

  const canReorder = noteType.fields.length > 1
  return <div className="overflow-x-auto rounded-xl border border-slate-200">
    <table aria-label="필드 구성" className="w-full min-w-[640px] table-fixed text-left text-sm">
      <colgroup><col className="w-24" /><col className="w-[26%]" /><col /><col /><col className="w-28" /></colgroup>
      <thead className="bg-slate-50 text-xs text-slate-600">
        <tr className="divide-x divide-slate-200/60">
          <th scope="col" className="py-2.5 text-center font-semibold">순서</th>
          <th scope="col" className="px-4 font-semibold">필드 이름</th>
          <th scope="col" className="px-3 font-semibold">예시 1</th>
          <th scope="col" className="px-3 font-semibold">예시 2</th>
          <th scope="col" className="text-center font-semibold">관리</th>
        </tr>
      </thead>
      <tbody>{noteType.fields.map(field => {
        const { order, name } = field
        const target = drag?.over === order && drag.from !== order
        const indicator = target
          ? drag.from > order ? 'bg-indigo-50 shadow-[inset_0_2px_#818cf8]' : 'bg-indigo-50 shadow-[inset_0_-2px_#818cf8]'
          : drag?.from === order ? 'bg-slate-100' : 'hover:bg-slate-50/60'
        return <tr key={name} data-order={order} className={`divide-x divide-slate-100 border-t border-slate-100 ${indicator}`}>
          <td className="py-1.5">
            <div className="flex items-center justify-center gap-1.5">
              <span aria-hidden="true" title={canReorder ? '드래그해서 순서 변경' : undefined}
                className={`rounded px-0.5 py-2 ${canReorder ? 'touch-none cursor-grab text-slate-400 hover:bg-slate-100 hover:text-indigo-600 active:cursor-grabbing' : 'text-slate-200'}`}
                onPointerDown={event => {
                  if (!canReorder || dragging || event.button !== 0) return
                  event.currentTarget.setPointerCapture(event.pointerId)
                  setDrag({ pointer: event.pointerId, from: order, over: order })
                }}
                onPointerMove={event => {
                  if (!drag || drag.pointer !== event.pointerId) return
                  const over = dropOrder(event)
                  if (drag.over !== over) setDrag({ ...drag, over })
                }}
                onPointerUp={event => {
                  if (!drag || drag.pointer !== event.pointerId) return
                  const to = dropOrder(event)
                  setDrag(null)
                  if (to !== null && to !== drag.from) void onReorder(drag.from, to)
                }}
                onLostPointerCapture={event => { if (event.pointerId === drag?.pointer) setDrag(null) }}
                onPointerCancel={event => { if (event.pointerId === drag?.pointer) setDrag(null) }}>
                <GripVertical size={16} />
              </span>
              <span className="text-xs font-semibold tabular-nums text-slate-500">{String(order + 1).padStart(2, '0')}</span>
              <div className="flex flex-col">
                <button type="button" title="위로" aria-label={`${name} 위로`} disabled={order === 0 || dragging}
                  onClick={() => void onReorder(order, order - 1)} className={arrow}><ChevronUp size={15} /></button>
                <button type="button" title="아래로" aria-label={`${name} 아래로`} disabled={order === noteType.fields.length - 1 || dragging}
                  onClick={() => void onReorder(order, order + 1)} className={arrow}><ChevronDown size={15} /></button>
              </div>
            </div>
          </td>
          <th scope="row" className="px-2 font-medium">
            <input aria-label={`${order + 1}번 필드 이름`} defaultValue={name} onBlur={event => {
              const value = event.currentTarget.value.trim()
              event.currentTarget.value = name
              if (value && value !== name) void onRename(order, value)
            }} onKeyDown={event => {
              if (event.nativeEvent.isComposing) return
              if (event.key === 'Escape') event.currentTarget.value = name
              if (event.key === 'Escape' || event.key === 'Enter') event.currentTarget.blur()
            }} className="w-full rounded-lg bg-transparent px-2 py-2 text-slate-800 hover:bg-white focus:bg-white" />
          </th>
          {[0, 1].map(index => <td key={index} className="px-3 py-2 text-slate-600">
            <FieldSample value={noteType.notes[index]?.[order]} />
          </td>)}
          <td><div className="flex items-center justify-center gap-1">
            <button type="button" title="내용 이동" aria-label={`${name} 내용 이동`} onClick={() => onMove(field)}
              disabled={!canReorder} className="rounded-lg p-2 text-indigo-600 hover:bg-indigo-50 disabled:opacity-25"><ArrowRightLeft size={15} /></button>
            {field.protected
              ? <span className="whitespace-nowrap text-xs text-slate-600" title="Anki에서 삭제를 제한한 필드입니다">삭제 보호</span>
              : <button type="button" title="필드 삭제" aria-label={`${name} 필드 삭제`} disabled={!canReorder} onClick={() => onDelete(field)}
                  className="rounded-lg p-2 text-rose-500 hover:bg-rose-50 disabled:opacity-25"><Trash2 size={15} /></button>}
          </div></td>
        </tr>
      })}</tbody>
    </table>
  </div>
}
