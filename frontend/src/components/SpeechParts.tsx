import { useEffect, useRef, type ReactNode } from 'react'

/** 구역: 작은 제목 + 오른쪽 도구, 구역 사이는 선. */
export function Section({ title, aside, children }: { title?: string; aside?: ReactNode; children: ReactNode }) {
  return <section className="space-y-3 border-t border-slate-100 pt-5 first:border-t-0 first:pt-0">
    {title && <div className="flex min-h-7 items-center justify-between gap-3">
      <h3 className="text-xs font-semibold tracking-wide text-slate-500">{title}</h3>
      {aside}
    </div>}
    {children}
  </section>
}

/** 펼침·접힘: 높이를 grid-template-rows로 부드럽게 바꾼다. 접혀 있을 때는 inert. */
export function Disclosure({ open, id, children }: { open: boolean; id: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = ref.current
    element?.toggleAttribute('inert', !open)
    if (!open || !element?.scrollIntoView) return
    // 펼친 내용이 창 아래로 숨지 않게, 펼침이 끝날 즈음 보이는 곳까지 스크롤한다.
    const timer = window.setTimeout(() => element.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 200)
    return () => window.clearTimeout(timer)
  }, [open])
  return <div id={id} ref={ref} className="disclosure" data-open={open || undefined} aria-hidden={!open}>
    <div>{children}</div>
  </div>
}
