import { FolderTree, Replace } from 'lucide-react'
import type { NoteType, ToolInput } from '../api'

type Props = Pick<ToolInput, 'rows' | 'scope'> & {
  noteType: NoteType
  busy?: boolean
  onTools: (input: ToolInput) => Promise<boolean>
}

const button = 'inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 px-3 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-indigo-600 disabled:opacity-40'

export function NoteTools({ rows, scope, busy, onTools }: Props) {
  const disabled = busy || !rows.length
  return <>
    <button className={button} disabled={disabled} onClick={() => void onTools({ kind: 'replace', rows, scope })}>
      <Replace size={15} aria-hidden />찾기·바꾸기
    </button>
    <button className={button} disabled={disabled} onClick={() => void onTools({ kind: 'organize', rows, scope })}>
      <FolderTree size={15} aria-hidden />덱·태그
    </button>
  </>
}
