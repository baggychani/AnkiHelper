import { useMemo, useRef, useState } from 'react'

export type Entry = { row: number; text: string; name: string; status: 'ready' | 'missing' | 'ambiguous' | 'skip'; reason: string }
export type Preview = { token: string; entries: Entry[]; unused: string[]; updated: number; tasks: number; characters: number; cached?: number; current?: string }
const labels = { ready: '연결 예정', missing: '누락', ambiguous: '여러 파일 일치', skip: '건너뜀', unused: '미연결 파일' }
const button = 'select-none rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-45'
const pageSize = 30

export function Review({ plan, speech = false }: { plan: Preview; speech?: boolean }) {
  const [filter, setFilter] = useState<keyof typeof labels>(() =>
    plan.entries.find(e => e.status === 'ready')?.status ?? plan.entries[0]?.status ?? 'unused')
  const [page, setPage] = useState(0)
  // 마지막 페이지가 짧아도 목록 높이를 줄이지 않는다. 줄면 스크롤이 위로 밀려 버튼이 손 밑에서 도망간다.
  const list = useRef<HTMLDivElement>(null)
  const [minHeight, setMinHeight] = useState(0)
  const go = (next: number) => {
    const height = list.current?.offsetHeight ?? 0
    setMinHeight(current => Math.max(current, height))
    setPage(next)
  }
  const groups = useMemo(() => ({
    ready: plan.entries.filter(e => e.status === 'ready'),
    missing: plan.entries.filter(e => e.status === 'missing'),
    ambiguous: plan.entries.filter(e => e.status === 'ambiguous'),
    skip: plan.entries.filter(e => e.status === 'skip'),
    unused: plan.unused,
  }), [plan])
  const pages = Math.ceil(groups[filter].length / pageSize)
  const start = page * pageSize
  return <>
    <div className="flex flex-wrap items-center gap-1.5">
      {(!speech || Object.values(groups).filter(group => group.length).length > 1) && (Object.keys(labels) as (keyof typeof labels)[]).map(key =>
        !!groups[key].length && <button key={key} aria-pressed={filter === key} onClick={() => { setFilter(key); setPage(0); setMinHeight(0) }}
          className="rounded-lg border px-2.5 py-1.5 text-xs aria-pressed:border-indigo-600 aria-pressed:bg-indigo-50 aria-pressed:underline">
          {speech && key === 'ready' ? '만들 음성' : labels[key]} {groups[key].length.toLocaleString()}
        </button>)}
      {pages > 1 && <div className="ml-auto flex select-none items-center gap-2 tabular-nums">
        <button className={button} disabled={!page} onClick={() => go(page - 1)}>이전</button>
        {page + 1} / {pages}
        <button className={button} disabled={page + 1 >= pages} onClick={() => go(page + 1)}>다음</button>
      </div>}
    </div>
    <div ref={list} style={minHeight ? { minHeight } : undefined}>
    {filter === 'unused' ? <ul className="list-inside list-disc break-all">{groups.unused.slice(start, start + pageSize).map(n => <li key={n}>{n}</li>)}</ul>
      : <table className="w-full table-fixed text-left text-sm [overflow-wrap:anywhere]" aria-label="미디어 연결 미리보기">
        <thead className="bg-slate-50 text-xs"><tr><th className="w-14 p-2">행</th><th>원문</th><th>파일명</th><th className="w-32">처리 내용</th></tr></thead>
        <tbody>{groups[filter].slice(start, start + pageSize).map(e => <tr key={e.row} className="border-b align-top [&>td]:p-2">
          <td>{e.row}</td><td>{e.text}</td><td>{e.name || '—'}</td><td>{e.reason}</td>
        </tr>)}</tbody>
      </table>}
    </div>
  </>
}
