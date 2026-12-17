import { useId, useMemo, useState } from 'react'
import type { MatchMode, NoteType, ToolRequest } from '../api'

const box = 'mt-1 w-full min-w-0 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 outline-indigo-500'
const splitTags = (text: string) => text.trim().split(/\s+/).filter(Boolean)

export function ToolSetup({ item, request, onChange }: {
  item: NoteType
  request: ToolRequest
  onChange: (request: ToolRequest) => void
}) {
  if ('organize' in request) return <Organize item={item} data={request.organize} onChange={onChange} />
  const data = request.replace
  const change = (patch: Partial<typeof data>) => onChange({ replace: { ...data, ...patch } })
  return <>
    <div className="grid grid-cols-2 gap-4">
      <label>대상 열
        <select className={box} value={data.column} onChange={e => change({ column: Number(e.target.value) })}>
          {item.fields.map(field => <option key={field.order} value={field.order}>{field.name}</option>)}
        </select>
      </label>
      <label>일치 조건
        <select className={box} value={data.mode} onChange={e => change({ mode: e.target.value as MatchMode })}>
          <option value="contains">모든 위치</option>
          <option value="prefix">맨 앞에서만</option>
          <option value="suffix">맨 뒤에서만</option>
          <option value="exact">전체 일치</option>
        </select>
      </label>
      <label>찾을 내용
        <textarea autoFocus rows={3} className={box} value={data.find} onChange={e => change({ find: e.target.value })} />
      </label>
      <label>바꿀 내용
        <textarea rows={3} className={box} placeholder="비워 두면 찾은 부분을 지웁니다" value={data.replacement}
          onChange={e => change({ replacement: e.target.value })} />
      </label>
    </div>
    <label className="flex items-center gap-2"><input type="checkbox" className="size-4 accent-indigo-600"
      checked={data.case_sensitive} onChange={e => change({ case_sensitive: e.target.checked })} />대소문자 구분</label>
    <p className="text-xs leading-5 text-slate-600">예를 들어 뜻 앞의 ①만 지우려면 ‘맨 앞에서만’을 고르고 바꿀 내용을 비워 두세요.
      HTML 태그와 음성 파일명은 검색에서 제외합니다. 서로 다른 서식에 걸친 문구는 한 번에 찾지 않습니다.</p>
  </>
}

function Organize({ item, data, onChange }: {
  item: NoteType
  data: Extract<ToolRequest, { organize: unknown }>['organize']
  onChange: (request: ToolRequest) => void
}) {
  const decks = useId()
  const tags = useId()
  const [adding, setAdding] = useState(() => data.add_tags.join(' '))
  const [removing, setRemoving] = useState(() => data.remove_tags.join(' '))
  const existing = useMemo(() => Array.from(new Set(data.rows.flatMap(row => item.tags?.[row] ?? []))).sort(),
    [data.rows, item.tags])
  const change = (patch: Partial<typeof data>) => onChange({ organize: { ...data, ...patch } })
  return <>
    <label className="block">이동할 덱
      <input autoFocus className={box} list={decks} placeholder="현재 덱 유지" value={data.deck}
        onChange={e => change({ deck: e.target.value })} />
    </label>
    <datalist id={decks}>{item.decks?.map(deck => <option key={deck.id} value={deck.name} />)}</datalist>
    <p className="text-xs leading-5 text-slate-600">기존 덱을 선택하거나 힌디어::동사처럼 입력하세요. 없는 덱은 새로 만듭니다.
      각 노트에서 만들어진 카드를 모두 옮기며, 학습 일정과 복습 기록은 유지합니다.</p>
    <div className="grid grid-cols-2 gap-4">
      <label>추가할 태그
        <input className={box} list={tags} placeholder="기말고사" value={adding}
          onChange={e => { setAdding(e.target.value); change({ add_tags: splitTags(e.target.value) }) }} />
      </label>
      <label>제거할 태그
        <input className={box} list={tags} placeholder="예전 태그" value={removing}
          onChange={e => { setRemoving(e.target.value); change({ remove_tags: splitTags(e.target.value) }) }} />
      </label>
    </div>
    <datalist id={tags}>{existing.map(tag => <option key={tag} value={tag} />)}</datalist>
    <p className="text-xs leading-5 text-slate-600">여러 태그는 공백으로 구분하세요. 시험::기말고사처럼 계층을 만들 수 있습니다.
      제거할 때는 입력한 태그만 지우고 하위 태그는 유지합니다.</p>
  </>
}
