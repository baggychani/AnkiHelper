import { useEffect, useState } from 'react'
import { open, save } from '@tauri-apps/plugin-dialog'
import { FileSpreadsheet, FileDown, Redo2, Undo2 } from 'lucide-react'
import { api, type NoteType, type PasteInput, type ToolInput, type Workspace } from '../api'
import { BulkDialog, type BulkSource } from './BulkDialog'

type Options = {
  selected?: NoteType
  history?: Workspace['bulk_history']
  busy: boolean
  runFileAction: (action: () => Promise<boolean>) => Promise<boolean>
  flushEdits: () => Promise<boolean>
  onChange: (workspace: Workspace) => void
  notify: (message: string) => void
  onError: (message: string) => void
}

const button = 'inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 px-3 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-indigo-600 disabled:opacity-40'

export function useBulkEditing({ selected, history, busy, runFileAction, flushEdits, onChange, notify, onError }: Options) {
  const [source, setSource] = useState<BulkSource | null>(null)

  function prepare(task: (type: NoteType) => Promise<void> | void) {
    if (!selected || source) return Promise.resolve(false)
    return runFileAction(async () => {
      try {
        if (!await flushEdits()) return false
        await task(selected)
        return true
      } catch (error) {
        onError(error instanceof Error ? error.message : '표 작업을 완료하지 못했습니다.')
        return false
      }
    })
  }

  const importTable = () => prepare(async () => {
    const path = await open({ multiple: false, filters: [{ name: '엑셀 및 표 데이터', extensions: ['xlsx', 'csv', 'tsv', 'txt'] }] })
    if (typeof path === 'string') setSource({ path, table: await api.inspectTable(path) })
  })
  const exportTable = () => prepare(async (type) => {
    const name = type.name.replace(/[\\/:*?"<>|]/g, '_')
    const path = await save({ defaultPath: `${name}_편집용.xlsx`, filters: [{ name: '편집용 엑셀', extensions: ['xlsx'] }] })
    if (!path) return
    await api.exportLinked(type.id, path)
    notify('편집용 엑셀을 저장했습니다. 숨김 시트에 원본 내용도 들어 있습니다.')
  })
  const change = (direction: 'undo' | 'redo') => {
    if (!history?.[direction]) return
    prepare(async (type) => {
      onChange(await api.bulkHistory(type.id, direction))
      notify(direction === 'undo' ? '노트 편집을 되돌렸습니다.' : '노트 편집을 다시 실행했습니다.')
    })
  }

  useEffect(() => {
    if (!selected || source || busy || (!history?.undo && !history?.redo)) return
    const shortcut = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || !(event.ctrlKey || event.metaKey) || event.altKey) return
      if (event.target instanceof Element && event.target.closest('input:not([type="checkbox"]), textarea, [contenteditable], dialog')) return
      const key = event.key.toLowerCase()
      if (key !== 'z' && key !== 'y') return
      const direction = key === 'y' || event.shiftKey ? 'redo' : 'undo'
      if (!history[direction]) return
      event.preventDefault()
      change(direction)
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  })

  const actions = <>
    <button className={button} disabled={busy} onClick={importTable} title="현재 노트 유형에 XLSX, CSV, TSV, TXT 반영">
      <FileSpreadsheet size={15} aria-hidden />엑셀 반영
    </button>
    <button className={button} disabled={busy} onClick={exportTable} title="GUID와 비교용 원본이 포함된 XLSX 저장">
      <FileDown size={15} aria-hidden />편집용 엑셀
    </button>
    <div className="flex gap-1">
      <button className={button} disabled={busy || !history?.undo} onClick={() => change('undo')}
        title="노트 편집 실행 취소 (Ctrl+Z)" aria-label="노트 편집 실행 취소"><Undo2 size={16} /></button>
      <button className={button} disabled={busy || !history?.redo} onClick={() => change('redo')}
        title="노트 편집 다시 실행 (Ctrl+Shift+Z 또는 Ctrl+Y)" aria-label="노트 편집 다시 실행"><Redo2 size={16} /></button>
    </div>
  </>

  const dialog = source && selected && <BulkDialog source={source} noteType={selected}
    onCancel={() => setSource(null)}
    onApply={async (token) => {
      await runFileAction(async () => {
        onChange(await api.applyBulk(selected.id, token))
        setSource(null)
        notify('작업본에 반영했습니다. Ctrl+Z로 되돌리거나 Ctrl+S로 저장하세요.')
        return true
      })
    }}
  />
  return {
    actions, dialog, open: !!source,
    onPasteRange: (paste: PasteInput) => prepare(() => setSource({ paste })),
    onTools: (tool: ToolInput) => prepare(() => setSource({ tool })),
  }
}
