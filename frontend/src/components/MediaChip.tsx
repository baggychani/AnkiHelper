import { ArrowRight, Image, Music2 } from 'lucide-react'
import type { ReactNode } from 'react'

type Props = {
  filename: string
  isSound: boolean
  active?: boolean
  children?: ReactNode
}

export function MediaChip({ filename, isSound, active = true, children }: Props) {
  const MediaIcon = isSound ? Music2 : Image
  const showMedia = () => {
    sessionStorage.setItem('ankihelper:media-focus', filename)
    window.dispatchEvent(new CustomEvent('ankihelper:navigate', { detail: 'media' }))
  }
  return <button type="button" tabIndex={active ? 0 : -1} onClick={showMedia}
    title={`${filename} · 미디어 관리에서 확인`}
    className="inline-flex h-8 max-w-full min-w-0 items-center gap-1.5 rounded-lg bg-violet-50 px-2 text-left text-[11px] font-semibold text-violet-700 hover:bg-violet-100">
    <MediaIcon aria-hidden size={13} className="shrink-0" />
    <span className="min-w-0 truncate">{children ?? filename}</span>
    <ArrowRight aria-hidden size={12} className="shrink-0 opacity-60" />
  </button>
}
