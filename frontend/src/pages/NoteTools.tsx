import { AudioLines, FolderTree, ListChecks, Paperclip, Replace } from 'lucide-react'
import type { NoteType, ToolInput } from '../api'

type Props = Pick<ToolInput, 'rows' | 'scope'> & {
  noteType: NoteType
  busy?: boolean
  onTools: (input: ToolInput) => Promise<boolean>
}

export function NoteTools({ rows, scope, busy, onTools }: Props) {
  const disabled = busy || !rows.length
  return <>
    <button type="button" title="찾기·바꾸기" disabled={disabled} onClick={() => void onTools({ kind: 'replace', rows, scope })}>
      <Replace size={15} aria-hidden />찾기·바꾸기
    </button>
    <button type="button" title="덱·태그" disabled={disabled} onClick={() => void onTools({ kind: 'organize', rows, scope })}>
      <FolderTree size={15} aria-hidden />덱·태그
    </button>
    <button type="button" title="중복·정리" disabled={disabled} onClick={() => void onTools({ kind: 'cleanup', rows, scope })}>
      <ListChecks size={15} aria-hidden />중복·정리
    </button>
    <button type="button" data-section title="미디어 연결" disabled={disabled} onClick={() => void onTools({ kind: 'folder', rows, scope })}>
      <Paperclip size={15} aria-hidden />미디어 연결
    </button>
    <button type="button" title="Azure TTS" disabled={disabled} onClick={() => void onTools({ kind: 'speech', rows, scope })}>
      <AudioLines size={15} aria-hidden />Azure TTS
    </button>
  </>
}
