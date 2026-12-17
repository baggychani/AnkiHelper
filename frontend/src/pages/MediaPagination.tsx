import { ChevronLeft, ChevronRight } from 'lucide-react'

// Keep both ends reachable without mounting a button for every page in a large deck.
function pageNumbers(current: number, pages: number) {
  if (pages <= 7) return Array.from({ length: pages }, (_, index) => index)
  const last = pages - 1
  if (current < 4) return [0, 1, 2, 3, 4, null, last]
  if (current > last - 4) return [0, null, last - 4, last - 3, last - 2, last - 1, last]
  return [0, null, current - 1, current, current + 1, null, last]
}

const button = 'inline-flex h-8 min-w-8 items-center justify-center rounded-lg px-1 hover:bg-slate-100 disabled:opacity-40 aria-[current=page]:bg-indigo-50 aria-[current=page]:font-semibold aria-[current=page]:text-indigo-700'

export function MediaPagination({ total, current, pages, sizes, pageSize, onPage, onPageSize }: {
  total: number
  current: number
  pages: number
  sizes: number[]
  pageSize: number
  onPage: (page: number) => void
  onPageSize: (size: number) => void
}) {
  return <div className="mt-3 flex shrink-0 items-center gap-2 text-xs tabular-nums text-slate-600">
    <span role="status" className="min-w-0 flex-1 truncate">
      총 {total.toLocaleString()}개<span className="sr-only">, 전체 {pages}페이지 중 {current + 1}페이지</span>
    </span>
    {pages > 1 && <nav aria-label="미디어 목록 페이지" className="flex items-center gap-0.5">
      <button type="button" className={button} aria-label="이전" disabled={!current} onClick={() => onPage(current - 1)}>
        <ChevronLeft size={15} />
      </button>
      {pageNumbers(current, pages).map((index, slot) => index === null
        ? <span key={'gap-' + slot} aria-hidden="true" className="px-1">…</span>
        : <button key={index} type="button" className={button} aria-current={current === index ? 'page' : undefined}
            aria-label={`${index + 1}페이지`} onClick={() => onPage(index)}>{index + 1}</button>)}
      <button type="button" className={button} aria-label="다음" disabled={current === pages - 1} onClick={() => onPage(current + 1)}>
        <ChevronRight size={15} />
      </button>
    </nav>}
    <div className="flex flex-1 justify-end">
      <select aria-label="페이지당 표시 수" value={pageSize} className="h-8 rounded-lg border border-slate-200 bg-white px-2"
        onChange={event => onPageSize(Number(event.target.value))}>
        {sizes.map(size => <option key={size} value={size}>{size}개씩</option>)}
      </select>
    </div>
  </div>
}
