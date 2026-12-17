import { useRef, useState } from 'react'
import { Copy } from 'lucide-react'
import type { CardRemoval } from '../api'
import { Dialog } from './Dialog'
import { Modal } from './Modal'

export type CardRemovalPrompt = {
  action: 'move' | 'design' | 'delete'
  detail: CardRemoval
  decide: (approved: boolean) => void
}

export function CardRemovalDialog({ action, detail, decide }: CardRemovalPrompt) {
  return <Modal
    title={action === 'delete' ? `노트 ${detail.notes?.toLocaleString()}개를 삭제할까요?`
      : action === 'move' ? '노트를 옮기면 카드가 삭제됩니다' : '디자인을 가져오면 카드가 삭제됩니다'}
    description={<>
      <ul className="space-y-1 rounded-xl bg-amber-50 p-3 text-amber-950">
        <li>삭제할 카드 {detail.cards.toLocaleString()}개</li>
        <li>이 중 학습한 카드 {detail.reviewed_cards.toLocaleString()}개</li>
        <li>삭제할 복습 기록 {detail.reviews.toLocaleString()}건</li>
      </ul>
      {detail.templates.length > 0 && <>
        <p className="mt-3 text-slate-700">삭제 대상 카드 유형</p>
        <ul className="max-h-24 list-disc overflow-auto break-words pl-5 text-slate-700">
          {detail.templates.map((name, index) => <li key={index}>{name}</li>)}
        </ul>
      </>}
      {detail.backup !== false && <p className="mt-3 text-slate-700">계속하면 변경 직전의 전체 작업본을 이 컴퓨터에 별도 APKG 복구본으로 저장한 뒤 카드를 삭제합니다.</p>}
      {action === 'delete' && <p className="mt-3 text-slate-700">저장 전에는 Ctrl+Z로 복원할 수 있습니다. 수정한 APKG를 Anki에 다시 가져와도 기존 컬렉션의 노트는 자동으로 삭제되지 않습니다.</p>}
    </>}
    tone="danger"
    confirmLabel={action === 'delete' ? '노트 삭제' : action === 'move' ? '카드 삭제 후 노트 이동' : '카드 삭제 후 디자인 적용'}
    onCancel={() => decide(false)}
    onConfirm={() => decide(true)}
  />
}

export function RecoveryPathDialog({ path, onClose }: { path: string; onClose: () => void }) {
  const pathInput = useRef<HTMLTextAreaElement>(null)
  const [message, setMessage] = useState('')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(path)
      setMessage('복구본 경로를 복사했습니다.')
    } catch {
      pathInput.current?.focus()
      pathInput.current?.select()
      setMessage('자동 복사를 할 수 없습니다. 선택된 경로를 Ctrl+C로 복사하세요.')
    }
  }

  return <Dialog label="APKG 복구본을 저장했습니다" onDismiss={onClose}>
    <div className="w-full max-w-lg rounded-[22px] bg-white p-6 shadow-2xl">
      <h3 className="text-lg text-slate-900">APKG 복구본을 저장했습니다</h3>
      <p className="mt-2 text-sm leading-6 text-slate-600">카드를 삭제하기 직전의 전체 작업본입니다. 이전 상태가 필요하면 아래 파일을 열어 주세요.</p>
      <p className="mt-2 text-sm leading-6 text-slate-700">현재 작업을 저장할 때까지 복구본을 이동하거나 수정하지 마세요.</p>
      <textarea aria-label="APKG 복구본 경로" ref={pathInput} readOnly rows={3} value={path}
        className="mt-3 w-full select-text break-all rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm" />
      <p role="status" className="text-xs text-slate-700">{message}</p>
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={copy} className="inline-flex items-center gap-2 rounded-xl border border-slate-200 px-4 py-2.5 text-sm text-slate-700"><Copy size={14} />경로 복사</button>
        <button onClick={onClose} className="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm text-white">확인</button>
      </div>
    </div>
  </Dialog>
}
