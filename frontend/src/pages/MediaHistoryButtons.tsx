import { useEffect } from 'react'
import { Redo2, Undo2 } from 'lucide-react'
import type { Workspace } from '../api'

type Props = {
  history?: Workspace['media_history']
  disabled: boolean
  onChange: (direction: 'undo' | 'redo') => Promise<void>
}

export function MediaHistoryButtons({ history, disabled, onChange }: Props) {
  useEffect(() => {
    if (disabled || (!history?.undo && !history?.redo)) return
    const handle = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey || !(event.ctrlKey || event.metaKey)) return
      const key = event.key.toLowerCase()
      if (key !== 'z' && key !== 'y') return
      if (document.querySelector('dialog[open], [role="dialog"], [role="alertdialog"]')) return
      if (event.target instanceof Element && event.target.closest('input:not([type="checkbox"]), textarea, [contenteditable]')) return
      const direction = key === 'y' || event.shiftKey ? 'redo' : 'undo'
      if (!history[direction]) return
      event.preventDefault()
      void onChange(direction)
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [disabled, history, onChange])

  return <div className="inline-flex h-10 items-center rounded-xl border border-slate-200 p-0.5">
    {(['undo', 'redo'] as const).map(direction => {
      const entry = history?.[direction]
      const undo = direction === 'undo'
      const Icon = undo ? Undo2 : Redo2
      const label = undo ? '미디어 삭제 취소' : '미디어 삭제 다시 실행'
      const shortcut = undo ? 'Ctrl+Z' : 'Ctrl+Y 또는 Ctrl+Shift+Z'
      return <button key={direction} type="button" disabled={disabled || !entry} aria-label={label}
        title={`${label}${entry ? ' · ' + entry.count.toLocaleString() + '개' : ''} (${shortcut})`}
        onClick={() => void onChange(direction)}
        className="grid size-8 place-items-center rounded-lg text-slate-700 hover:bg-slate-50 disabled:opacity-35">
        <Icon size={16} aria-hidden />
      </button>
    })}
  </div>
}
