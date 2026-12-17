import { useEffect, useRef, useState } from 'react'
import { ArrowRight, ArrowRightLeft, ChevronDown, ChevronUp, Music2, Plus, Trash2, Type } from 'lucide-react'
import { api, type Field, type NoteType } from '../api'
import { Card } from '../components/Card'
import { Dialog } from '../components/Dialog'
import { Modal } from '../components/Modal'

export function FieldsPage({ noteType, onRename, onAdd, onDelete, onReorder, onMove, onClone }: {
  noteType?: NoteType
  onRename: (order: number, name: string) => Promise<void>
  onAdd: (name: string) => Promise<void>
  onDelete: (order: number, expectedName: string) => Promise<void>
  onReorder: (order: number, newOrder: number) => Promise<void>
  onMove: (order: number, destination: number, mode: 'text' | 'media' | 'all') => Promise<number>
  onClone: (name: string) => Promise<void>
}) {
  const [newName, setNewName] = useState('')
  const [cloneName, setCloneName] = useState('')
  const [deleting, setDeleting] = useState<Field | null>(null)
  const [busyDelete, setBusyDelete] = useState(false)
  const [moving, setMoving] = useState<Field | null>(null)
  const [moveStep, setMoveStep] = useState<'destination' | 'payload' | 'confirm'>('destination')
  const [destination, setDestination] = useState<Field | null>(null)
  const [moveMode, setMoveMode] = useState<'text' | 'media' | 'all'>('all')
  const [summary, setSummary] = useState<{ filled: number; mixed: number; has_mixed: boolean; destination_filled: Record<string, number>; sample_text: string; sample_media: string } | null>(null)
  const [busyMove, setBusyMove] = useState(false)
  const [loadingSummary, setLoadingSummary] = useState(false)
  const [moveError, setMoveError] = useState('')
  const summaryRequest = useRef(0)

  useEffect(() => {
    summaryRequest.current += 1
    setMoving(null)
    setDestination(null)
    setSummary(null)
    setMoveError('')
    setLoadingSummary(false)
    return () => { summaryRequest.current += 1 }
  }, [noteType?.id])

  if (!noteType) return null
  const filled = deleting ? noteType.notes.filter((row) => Boolean(row[deleting.order]?.trim())).length : 0

  const loadSummary = async (field: Field) => {
    const request = ++summaryRequest.current
    setSummary(null)
    setMoveError('')
    setLoadingSummary(true)
    try {
      const next = await api.fieldContentSummary(noteType.id, field.order)
      if (request === summaryRequest.current) setSummary(next)
    } catch {
      if (request === summaryRequest.current) setMoveError('이동할 내용과 도착 필드를 확인하지 못했습니다. 다시 시도해 주세요.')
    } finally {
      if (request === summaryRequest.current) setLoadingSummary(false)
    }
  }

  const closeMove = () => {
    if (busyMove) return
    summaryRequest.current += 1
    setMoving(null)
    setDestination(null)
    setSummary(null)
    setMoveError('')
    setLoadingSummary(false)
  }

  const openMove = (field: Field) => {
    setMoving(field)
    setMoveStep('destination')
    setDestination(null)
    setMoveMode('all')
    void loadSummary(field)
  }

  const chooseDestination = (field: Field) => {
    if (!summary || loadingSummary || busyMove) return
    setDestination(field)
    if (summary?.has_mixed) {
      setMoveStep('payload')
      return
    }
    const destFilled = summary?.destination_filled?.[String(field.order)] ?? 0
    if (destFilled > 0) {
      setMoveMode('all')
      setMoveStep('confirm')
      return
    }
    void runMove(field, 'all')
  }

  const choosePayload = (mode: 'text' | 'media' | 'all') => {
    if (!destination || !summary || loadingSummary || busyMove) return
    setMoveMode(mode)
    const destFilled = summary?.destination_filled?.[String(destination.order)] ?? 0
    if (destFilled > 0) {
      setMoveStep('confirm')
      return
    }
    void runMove(destination, mode)
  }

  const runMove = async (target: Field, mode: 'text' | 'media' | 'all') => {
    if (!moving || !summary || loadingSummary || busyMove) return
    setBusyMove(true)
    setMoveError('')
    try {
      await onMove(moving.order, target.order, mode)
      setMoving(null)
      setDestination(null)
      setSummary(null)
    } catch (caught) {
      setMoveError(caught instanceof Error ? caught.message : '내용을 이동하지 못했습니다. 다시 시도해 주세요.')
    } finally {
      setBusyMove(false)
    }
  }

  return <div className="mx-auto max-w-[1420px] space-y-5">
    <Card title="필드 구성">
      <p className="-mt-2 mb-5 text-sm text-slate-400">이름을 바꾸면 카드 디자인의 필드 참조도 함께 바뀝니다. 위·아래 버튼으로 순서를 바꾸고, 내용이 잘못된 칸에 들어갔다면 이동 버튼으로 텍스트와 미디어를 옮길 수 있습니다.</p>
      <p className="-mt-2 mb-4 text-sm text-slate-600">필드 수나 순서를 바꾸면 기존 Anki 컬렉션에 다시 가져올 때 충돌할 수 있습니다. 병합해도 기존 순서가 유지될 수 있으니 정렬 기준을 확인하세요.</p>
      <div className="mb-5 overflow-auto rounded-xl border border-slate-200">
        <table className="min-w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-400"><tr>{noteType.fields.map((field) => <th key={field.order} className="px-3 py-2 font-semibold">{field.name}</th>)}</tr></thead>
          <tbody>{noteType.notes.slice(0, 2).map((row, index) => <tr key={index} className="border-t border-slate-100">{noteType.fields.map((field) => <td key={field.order} className="max-w-[180px] truncate px-3 py-2 text-slate-600">{row[field.order] || '—'}</td>)}</tr>)}</tbody>
        </table>
      </div>
      <div className="grid gap-2 md:grid-cols-2">{noteType.fields.map((field, index) => (
        <div key={`${field.order}-${field.name}`} className="flex items-center gap-2 rounded-xl border border-slate-200 px-3 py-2">
          <div className="flex flex-col">
            <button title="위로" disabled={index === 0} onClick={() => void onReorder(field.order, field.order - 1)} className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-20"><ChevronUp size={14} /></button>
            <button title="아래로" disabled={index >= noteType.fields.length - 1} onClick={() => void onReorder(field.order, field.order + 1)} className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-20"><ChevronDown size={14} /></button>
          </div>
          <span className="w-7 text-xs font-bold text-slate-400">{String(field.order + 1).padStart(2, '0')}</span>
          <input aria-label={`${field.order + 1}번 필드 이름`} defaultValue={field.name} onBlur={(event) => {
            const value = event.currentTarget.value.trim()
            event.currentTarget.value = field.name
            if (value && value !== field.name) void onRename(field.order, value)
          }} className="min-w-0 flex-1 bg-transparent text-sm font-medium focus-visible:outline-indigo-500" />
          <button title="내용 이동" onClick={() => void openMove(field)} className="rounded-lg p-2 text-indigo-600 hover:bg-indigo-50"><ArrowRightLeft size={15} /></button>
          {field.protected
            ? <span className="text-xs text-slate-600" title="Anki에서 삭제를 제한한 필드입니다">삭제 보호</span>
            : <button title="필드 삭제" onClick={() => setDeleting(field)} disabled={noteType.fields.length <= 1} className="rounded-lg p-2 text-rose-500 hover:bg-rose-50 disabled:opacity-25"><Trash2 size={15} /></button>}
        </div>
      ))}</div>
      <form className="mt-4 flex gap-2" onSubmit={async (event) => { event.preventDefault(); if (newName.trim()) { await onAdd(newName.trim()); setNewName('') } }}>
        <input value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="새 필드 이름" className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm outline-none focus:border-indigo-300" />
        <button className="inline-flex items-center gap-2 rounded-xl bg-[#151d31] px-4 text-sm font-semibold text-white"><Plus size={15} />필드 추가</button>
      </form>
    </Card>

    <Card title="새 노트 유형으로 저장">
      <p className="-mt-2 mb-4 text-sm leading-6 text-slate-600">지금 구성으로 새 유형을 만들고 현재 유형의 노트와 카드를 모두 옮깁니다. 원래 유형은 비어 있게 됩니다.<br />기존 Anki 컬렉션에 다시 가져올 때는 이미 있는 노트의 유형이 유지될 수 있습니다.</p>
      <div className="flex gap-2">
        <input value={cloneName} onChange={(event) => setCloneName(event.target.value)} placeholder="새 노트 유형 이름" className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm outline-none" />
        <button
          disabled={!cloneName.trim()}
          onClick={async () => { if (cloneName.trim()) { await onClone(cloneName.trim()); setCloneName('') } }}
          className={`rounded-xl border px-4 text-sm font-semibold transition ${cloneName.trim() ? 'border-indigo-200 text-indigo-700 hover:bg-indigo-50' : 'cursor-not-allowed border-slate-200 text-slate-300'}`}
        >
          저장
        </button>
      </div>
    </Card>

    {deleting && <Modal
      title={`‘${deleting.name}’ 필드를 삭제할까요?`}
      description={filled ? `${filled.toLocaleString()}개 노트에 내용이 있습니다. 필드 값과 템플릿 참조가 함께 삭제되며 저장 후에는 백업으로만 복구할 수 있습니다.` : '비어 있는 필드입니다. 템플릿의 필드 참조도 함께 삭제됩니다.'}
      tone="danger"
      confirmLabel={busyDelete ? '삭제 중…' : '필드 삭제'}
      onCancel={busyDelete ? undefined : () => setDeleting(null)}
      onConfirm={async () => {
        if (busyDelete) return
        setBusyDelete(true)
        try {
          await onDelete(deleting.order, deleting.name)
          setDeleting(null)
        } finally {
          setBusyDelete(false)
        }
      }}
    />}

    {moving && (
      <Dialog label="필드 내용 이동" onDismiss={busyMove ? undefined : closeMove}>
        <div className="w-full max-w-lg rounded-[22px] border border-white/70 bg-white p-6 shadow-2xl">
          <div className="mb-4 grid h-11 w-11 place-items-center rounded-xl bg-indigo-100 text-indigo-600"><ArrowRightLeft size={20} /></div>
          {loadingSummary && <p role="status" className="mb-3 text-sm text-slate-500">이동할 내용과 도착 필드를 확인하는 중…</p>}
          {moveError && <div role="alert" className="mb-3 rounded-xl bg-rose-50 p-3 text-sm text-rose-700">{moveError}{!summary && <button onClick={() => void loadSummary(moving)} className="ml-2 font-semibold underline">다시 시도</button>}</div>}
          {moveStep === 'destination' && (
            <>
              <h3 className="text-lg font-semibold">‘{moving.name}’ 내용을 어디로 옮길까요?</h3>
              <p className="mt-2 text-sm leading-6 text-slate-500">{summary ? `${summary.filled.toLocaleString()}개 노트에 내용이 있습니다.` : '도착할 필드를 선택하세요.'} 도착 필드에 이미 값이 있으면 뒤에 이어 붙입니다.</p>
              <div className="mt-5 max-h-72 space-y-2 overflow-y-auto">
                {noteType.fields.filter((field) => field.order !== moving.order).map((field) => {
                  const occupied = summary?.destination_filled?.[String(field.order)] ?? 0
                  return <button key={field.order} disabled={busyMove || loadingSummary || !summary} onClick={() => chooseDestination(field)} className="flex w-full items-center justify-between rounded-xl border border-slate-200 px-4 py-3 text-left hover:border-indigo-300 hover:bg-indigo-50 disabled:opacity-50">
                    <span><b className="block text-sm text-slate-700">{field.name}</b><small className="text-xs text-slate-400">{!summary ? '확인 필요' : occupied > 0 ? `${occupied.toLocaleString()}개 노트에 기존 내용 있음` : '비어 있는 필드'}</small></span>
                    <ArrowRight className="text-slate-300" size={16} />
                  </button>
                })}
              </div>
            </>
          )}
          {moveStep === 'payload' && destination && (
            <>
              <h3 className="text-lg font-semibold">무엇을 옮길까요?</h3>
              <p className="mt-2 text-sm leading-6 text-slate-500">‘{moving.name}’에는 텍스트와 미디어가 섞여 있습니다. 예: {summary?.sample_text || '텍스트'} + {summary?.sample_media || '사운드/이미지 태그'}</p>
              <div className="mt-5 grid gap-3">
                <button disabled={busyMove} onClick={() => choosePayload('text')} className="flex items-center gap-3 rounded-2xl border border-slate-200 px-4 py-3 text-left hover:border-indigo-300 hover:bg-indigo-50">
                  <span className="grid h-11 w-11 place-items-center rounded-xl bg-amber-100 text-amber-700"><Type size={20} /></span>
                  <span><b className="block text-sm text-slate-800">텍스트만</b><small className="text-xs text-slate-400">단어·뜻 같은 글자만 ‘{destination.name}’으로</small></span>
                </button>
                <button disabled={busyMove} onClick={() => choosePayload('media')} className="flex items-center gap-3 rounded-2xl border border-slate-200 px-4 py-3 text-left hover:border-indigo-300 hover:bg-indigo-50">
                  <span className="grid h-11 w-11 place-items-center rounded-xl bg-violet-100 text-violet-700"><Music2 size={20} /></span>
                  <span><b className="block text-sm text-slate-800">미디어만</b><small className="text-xs text-slate-400">사운드 태그 / 이미지 태그만 ‘{destination.name}’으로</small></span>
                </button>
                <button disabled={busyMove} onClick={() => choosePayload('all')} className="flex items-center gap-3 rounded-2xl border border-slate-200 px-4 py-3 text-left hover:border-indigo-300 hover:bg-indigo-50">
                  <span className="grid h-11 w-11 place-items-center rounded-xl bg-slate-900 text-white"><ArrowRightLeft size={20} /></span>
                  <span><b className="block text-sm text-slate-800">모두</b><small className="text-xs text-slate-400">칸 전체 내용을 ‘{destination.name}’으로</small></span>
                </button>
              </div>
            </>
          )}
          {moveStep === 'confirm' && destination && (
            <>
              <h3 className="text-lg font-semibold">도착 필드에 이미 내용이 있습니다</h3>
              <p className="mt-2 text-sm leading-6 text-slate-500">‘{destination.name}’에는 {(summary?.destination_filled?.[String(destination.order)] ?? 0).toLocaleString()}개 노트에 값이 있습니다. 이동하면 기존 내용 뒤에 이어 붙입니다.</p>
              <div className="mt-6 flex justify-end gap-2">
                <button onClick={() => setMoveStep(summary?.has_mixed ? 'payload' : 'destination')} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600">뒤로</button>
                <button disabled={busyMove} onClick={() => void runMove(destination, moveMode)} className="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">{busyMove ? '이동 중…' : '이어 붙이며 이동'}</button>
              </div>
            </>
          )}
          {moveStep !== 'confirm' && <div className="mt-6 flex justify-end"><button disabled={busyMove} onClick={closeMove} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600">취소</button></div>}
        </div>
      </Dialog>
    )}
  </div>
}

