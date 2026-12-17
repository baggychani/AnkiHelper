import { useState } from 'react'
import { ArrowLeft, X } from 'lucide-react'
import { api, request, type BulkPreview, type CardRemoval, type NoteType, type Workspace } from '../api'
import { Changes } from './BulkDialog'
import { CardRemovalDialog } from './CardRemovalDialogs'
import { Dialog } from './Dialog'

type Props = {
  noteType: NoteType
  rows: number[]
  onCancel: () => void
  onChange: (next: Workspace) => void
}
type Group = { rows: number[]; reviews: number[] }
type Scan = {
  groups: Group[]
  issues: { row: number; empty: number[]; blank: number; no_cards: boolean }[]
  revision: string
}
type Choice = { keep: number; sources: number[]; remove: number[] }
type Preview = BulkPreview & { removal?: CardRemoval }
const modes = {
  trim: '앞뒤 공백 제거', spaces: '연속 공백·탭을 한 칸으로', breaks: '줄바꿈을 <br>로 통일',
  html: 'HTML 서식 제거', regex: '정규식 치환', join: '필드 합치기', split: '구분자로 필드 나누기',
}
type Mode = keyof typeof modes
const button = 'rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-40 aria-pressed:border-indigo-500 aria-pressed:bg-indigo-50 aria-pressed:underline aria-pressed:underline-offset-4'
const primary = 'rounded-xl bg-indigo-600 px-4 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-40'
const input = 'block mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-indigo-500'
const check = 'size-4 shrink-0 accent-indigo-600'
const toggle = (items: number[], index: number) => items.includes(index) ? items.filter(i => i !== index) : [...items, index]
const choiceFor = (note: NoteType, keep: number): Choice => ({ keep, sources: note.fields.map(() => keep), remove: [] })

function FieldPicker({ label, item, selected, onChange, single, ordered }: {
  label: string; item: NoteType; selected: number[]; onChange: (next: number[]) => void; single?: boolean; ordered?: boolean
}) {
  if (single) return <label className="block">{label}
    <select className={input} value={selected[0]} onChange={e => onChange([Number(e.target.value)])}>
      {item.fields.map(f => <option key={f.order} value={f.order}>{f.name}</option>)}
    </select>
  </label>
  return <fieldset className="rounded-xl border border-slate-200 px-4 py-3">
    <legend className="px-1">{label}</legend>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      {item.fields.map(({ order, name }) => <label key={order} className="inline-flex items-center gap-2">
        <input type="checkbox" checked={selected.includes(order)} className={check} onChange={() => onChange(toggle(selected, order))} />
        {name}
      </label>)}
      <button className="ml-auto text-xs text-slate-600 underline" onClick={() => onChange(
        selected.length === item.fields.length ? [] : item.fields.map(f => f.order)
      )}>{selected.length === item.fields.length ? '모두 해제' : '모두 선택'}</button>
    </div>
    {ordered && selected.length > 0 && <p className="mt-2 text-xs text-indigo-800">선택 순서 · {selected.map(i => item.fields[i].name).join(' → ')}</p>}
  </fieldset>
}

function Pager({ index, count, onChange, label }: {
  index: number; count: number; onChange: (next: number) => void; label: string
}) {
  if (count <= 1) return null
  return <div className="flex items-center gap-2 text-xs">
    <button className={button} disabled={!index} aria-label={`이전 ${label}`} onClick={() => onChange(index - 1)}>이전</button>
    <span>{label} {index + 1} / {count.toLocaleString()}</span>
    <button className={button} disabled={index + 1 >= count} aria-label={`다음 ${label}`} onClick={() => onChange(index + 1)}>다음</button>
  </div>
}

function Compare({ item, group, choice, onChange }: {
  item: NoteType; group: Group; choice: Choice; onChange: (choice: Choice) => void
}) {
  const [page, setPage] = useState(0)
  const { keep, sources, remove } = choice
  const others = group.rows.filter(row => row !== keep)
  const shown = [keep, ...others.slice(page * 3, page * 3 + 3)]
  return <>
    <p className="text-xs leading-5 text-slate-600">기준 행의 덱·태그·학습 기록을 유지합니다. 각 필드에서 가져올 값을 하나씩 선택하세요.
      기준 행을 바꾸면 선택이 초기화됩니다. 삭제를 체크한 행만 별도 확인 후 제거합니다.</p>
    <Pager index={page} count={Math.ceil(others.length / 3)} onChange={setPage} label="비교 열" />
    <div className="overflow-x-auto rounded-xl border border-slate-200">
      <table className="w-full table-fixed text-left text-sm [overflow-wrap:anywhere]" style={{ minWidth: 132 + shown.length * 175 }} aria-label="중복 노트 비교">
        <thead className="bg-slate-50">
          <tr><th className="w-32 p-3 font-normal">기준 행</th>{shown.map(row =>
            <th key={row} className="border-l p-3 align-top font-normal">
              <label className="flex items-center gap-2"><input className={check} type="radio" name="keep"
                aria-label={`${row + 1}행을 기준으로`} checked={row === keep} onChange={() => onChange(choiceFor(item, row))} />
                {row + 1}행{row === keep && ' · 기준'}</label>
              <p className="mt-1 text-xs text-slate-600">복습 기록 {group.reviews[group.rows.indexOf(row)].toLocaleString()}건</p>
              <p className="text-xs text-slate-600">{item.row_decks?.[row]?.join(', ')}</p>
              <p className="text-xs text-slate-600">{item.tags?.[row]?.join(' ')}</p>
            </th>)}</tr>
        </thead>
        <tbody>{item.fields.map(({ name, order }) =>
          <tr key={order} className="border-t">
            <th className="p-3 font-normal">{name}<span className="block text-xs text-indigo-700">{sources[order] + 1}행 사용</span></th>
            {shown.map(row => <td key={row} className={`border-l align-top ${sources[order] === row ? 'bg-indigo-50' : ''}`}>
              <label className="flex cursor-pointer items-start gap-2 p-3">
                <input type="radio" name={`field-${order}`} className={check} aria-label={`${name} · ${row + 1}행 사용`}
                  checked={sources[order] === row} onChange={() => onChange({ ...choice, sources: sources.map((v, i) => i === order ? row : v) })} />
                <span className="max-h-40 min-w-0 overflow-auto whitespace-pre-wrap">{item.notes[row][order] || '빈칸'}</span>
              </label>
            </td>)}
          </tr>)}
          <tr className="border-t"><th className="p-3 font-normal">합친 뒤</th>{shown.map(row =>
            <td key={row} className="border-l p-3">{row === keep ? '기준 노트 유지' :
              <label className="flex items-center gap-2"><input type="checkbox" checked={remove.includes(row)} className={check}
                onChange={() => onChange({ ...choice, remove: toggle(remove, row) })} />{row + 1}행 삭제</label>}
            </td>)}</tr>
        </tbody>
      </table>
    </div>
  </>
}

function Issues({ item, issues }: { item: NoteType; issues: Scan['issues'] }) {
  const [page, setPage] = useState(0)
  return <>
    <Pager index={page} count={Math.ceil(issues.length / 30)} onChange={setPage} label="검사 결과" />
    <ul className="divide-y rounded-lg border">
      {issues.slice(page * 30, page * 30 + 30).map(issue =>
        <li key={issue.row} className="grid grid-cols-[5rem_1fr_2fr] gap-2 px-3 py-2">
          <span>{issue.row + 1}행</span><span className="truncate">{item.notes[issue.row][0] || '빈칸'}</span>
          <span>{[issue.empty.length ? `빈 필드 · ${issue.empty.map(k => item.fields[k].name).join(', ')}` : '',
            issue.blank ? `빈 카드 ${issue.blank}장` : '', issue.no_cards ? '카드 없음' : ''].filter(Boolean).join(' / ')}</span>
        </li>)}
    </ul>
  </>
}

export function CleanupDialog({ noteType: item, rows, onCancel, onChange }: Props) {
  const [cleaning, setCleaning] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<Preview>()
  const [confirm, setConfirm] = useState(false)
  const [keys, setKeys] = useState([0])
  const [required, setRequired] = useState(item.fields.map(f => f.order))
  const [trim, setTrim] = useState(false)
  const [ignoreCase, setIgnoreCase] = useState(false)
  const [scan, setScan] = useState<Scan>()
  const [issues, setIssues] = useState(false)
  const [index, setIndex] = useState(0)
  const [choice, setChoice] = useState<Choice>()
  const [mode, setMode] = useState<Mode>('trim')
  const [fields, setFields] = useState([0])
  const [targets, setTargets] = useState<number[]>([])
  const [separator, setSeparator] = useState(' ')
  const [overwrite, setOverwrite] = useState(false)
  const [pattern, setPattern] = useState('')
  const [replacement, setReplacement] = useState('')
  const combining = mode === 'join' || mode === 'split'
  const group = scan?.groups[index]
  const criteria = { keys, trim, ignore_case: ignoreCase }
  const post = <T,>(route: string, data: unknown) => request<T>(`/api/note-types/${item.id}/cleanup/${route}`, { method: 'POST', body: JSON.stringify(data) })
  async function run(task: () => Promise<void>) {
    if (pending) return
    setPending(true)
    setError('')
    try { await task() } catch (e) {
      setError(e instanceof Error ? e.message : '검사 중 오류가 발생했습니다.')
    } finally { setPending(false) }
  }

  const inspect = () => run(async () => {
    const next = await post<Scan>('inspect', { ...criteria, rows, required })
    setScan(next)
    setIssues(!next.groups.length)
    setIndex(0)
    setChoice(next.groups.length ? choiceFor(item, next.groups[0].rows[0]) : undefined)
  })
  const plan = () => run(async () => {
    const data = cleaning ? { rows, mode, fields, targets, separator, overwrite, pattern, replacement }
      : { ...criteria, ...choice, rows: group?.rows, revision: scan?.revision }
    setPreview(await post<Preview>('preview', data))
  })
  const apply = () => run(async () => {
    if (!preview) return
    const next = preview.removal
      ? await post<Workspace>('merge-delete', { token: preview.token, confirmation_token: preview.removal.token })
      : await api.applyBulk(item.id, preview.token)
    onChange(next)
  })
  const changeMode = (value: Mode) => {
    const first = fields[0] ?? 0
    setMode(value)
    setFields(value === 'split' ? [first] : fields)
    setTargets(value === 'join' ? [item.fields.length - 1] : [])
    setOverwrite(false)
  }
  const valid = fields.length > 0 && (mode !== 'regex' || pattern.length > 0) &&
    (mode !== 'join' || fields.length >= 2) && (mode !== 'split' || (targets.length >= 2 && !!separator))
  return <>
    <Dialog label="단어장 검사와 정리" onDismiss={pending ? undefined : onCancel}>
      <div className="flex max-h-[calc(100vh-32px)] w-full max-w-5xl flex-col overflow-hidden rounded-[22px] bg-white text-sm text-slate-800 shadow-2xl">
        <header className="flex shrink-0 items-center justify-between border-b px-5 py-4">
          <div><h2 className="text-lg">단어장 검사와 정리{preview && ' · 변경 미리보기'}</h2>
            <p className="text-xs text-slate-600">{item.name} · 대상 노트 {rows.length.toLocaleString()}개</p></div>
          <button className={button} onClick={onCancel} disabled={pending} aria-label="닫기"><X size={16} /></button>
        </header>
        <fieldset disabled={pending} aria-busy={pending} className="min-h-0 min-w-0 space-y-4 overflow-y-auto p-5">
          {!preview && !scan && <div className="flex gap-2">{['중복·빈칸 검사', '일괄 정리'].map((label, i) =>
            <button key={label} className={button} aria-pressed={cleaning === !!i}
              onClick={() => { setCleaning(!!i); setError('') }}>{label}</button>)}</div>}
          {preview ? <>
            <p>예상 카드 변화 {preview.card_delta}장 · 빈 카드 변화 {preview.blank_delta}장</p>
            {preview.removal && <p className="rounded-xl bg-amber-50 p-3 text-amber-950">
              기준 노트 {choice && choice.keep + 1}행 유지 · 삭제할 노트 {choice?.remove.map(i => i + 1).join(', ')}행
              {' '}· 카드 {preview.removal.cards}장과 복습 기록 {preview.removal.reviews}건이 삭제됩니다. 학습 기록은 합쳐지지 않습니다.
            </p>}
            <Changes preview={preview} tool />
          </> : cleaning ? <>
            <label className="block">작업
              <select className={input} value={mode} onChange={e => changeMode(e.target.value as Mode)}>
                {Object.entries(modes).map(([value, label]) =>
                  <option key={value} value={value} disabled={['join', 'split'].includes(value) && item.fields.length < 2}>{label}</option>)}
              </select>
            </label>
            <FieldPicker item={item} label={combining ? '원본 필드' : '정리할 필드'} selected={fields} onChange={setFields} single={mode === 'split'} ordered={mode === 'join'} />
            {mode === 'regex' && <>
              <div className="grid grid-cols-2 gap-3">
                <label>정규식<input className={input} value={pattern} onChange={e => setPattern(e.target.value)} placeholder="^① +" /></label>
                <label>바꿀 내용<input className={input} value={replacement} onChange={e => setReplacement(e.target.value)} placeholder="비우면 찾은 부분을 지웁니다" /></label>
              </div>
              <p className="text-xs text-slate-600">본문에만 적용합니다. HTML 태그와 음성 파일명, 빈칸 번호는 보호합니다. 그룹은 {'\\1'}처럼 참조합니다.</p>
            </>}
            {mode === 'html' && <p className="text-xs text-slate-600">줄바꿈, 음성 표기와 이미지 태그를 유지하고 글자 서식을 제거합니다.</p>}
            {combining && <>
              <label className="block">구분자<input className={input} value={separator} onChange={e => setSeparator(e.target.value)} /></label>
              <FieldPicker item={item} label="결과 필드" selected={targets} onChange={setTargets} single={mode === 'join'} ordered={mode === 'split'} />
              <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={overwrite}
                onChange={e => setOverwrite(e.target.checked)} />결과 필드의 기존 내용 덮어쓰기</label>
              <p className="text-xs text-slate-600">원본은 결과 필드로 지정한 경우에만 바뀝니다.
                {mode === 'split' && ' 나눈 개수가 맞지 않거나 서식·미디어·빈칸 문법이 있는 행은 건너뜁니다.'}</p>
            </>}
          </> : scan ? <>
            <div className="flex flex-wrap items-center gap-2">
              <button className={button} disabled={!scan.groups.length} aria-pressed={!issues} onClick={() => setIssues(false)}>중복 후보 {scan.groups.length.toLocaleString()}묶음</button>
              <button className={button} disabled={!scan.issues.length} aria-pressed={issues} onClick={() => setIssues(true)}>빈 필드·카드 {scan.issues.length.toLocaleString()}행</button>
              {!issues && <Pager label="후보 묶음" index={index} count={scan.groups.length} onChange={next => {
                setIndex(next)
                setChoice(choiceFor(item, scan.groups[next].rows[0]))
              }} />}
            </div>
            {!scan.groups.length && !scan.issues.length ? <p>중복 후보와 빈 필드·카드가 없습니다.</p>
              : issues ? <Issues item={item} issues={scan.issues} />
              : group && choice && <Compare key={index} item={item} group={group} choice={choice} onChange={setChoice} />}
          </> : <>
            <FieldPicker label="중복 비교 기준" item={item} selected={keys} onChange={setKeys} />
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={trim} onChange={e => setTrim(e.target.checked)} />앞뒤 공백 무시</label>
              <label className="flex items-center gap-2"><input type="checkbox" className={check} checked={ignoreCase} onChange={e => setIgnoreCase(e.target.checked)} />대소문자 무시</label>
            </div>
            <p className="text-xs text-slate-600">선택한 기준이 모두 채워져 있고 서로 일치한 노트만 비교합니다. 성조, 모음 기호, 서식은 구분합니다.</p>
            <FieldPicker label="빈칸을 검사할 필드" item={item} selected={required} onChange={setRequired} />
            <p className="text-xs text-slate-600">음성이나 이미지가 있으면 빈칸에서 제외합니다. 빈 카드와 카드가 없는 노트도 확인합니다.</p>
          </>}
        </fieldset>
        <footer className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t bg-slate-50 px-5 py-3">
          <div className="mr-auto text-xs">
            {error ? <span role="alert" className="text-amber-900">{error}</span> :
              <span role="status">{pending ? '처리 중…' : preview && !preview.updated && !preview.removal ? '변경할 내용이 없습니다.' : '저장 전에 Ctrl+Z로 되돌릴 수 있습니다.'}</span>}
          </div>
          {(preview || scan) && <button className={button} disabled={pending} onClick={() => {
            if (preview) setPreview(undefined)
            else setScan(undefined)
            setError('')
          }}><ArrowLeft size={14} className="mr-1 inline" />이전 단계</button>}
          <button className={button} disabled={pending} onClick={onCancel}>닫기</button>
          {preview
            ? <button className={primary} disabled={pending || (!preview.updated && !preview.removal)}
              onClick={() => preview.removal ? setConfirm(true) : void apply()}>
              {preview.removal ? '합치기·삭제 확인' : `${preview.updated.toLocaleString()}개 반영`}
            </button>
            : cleaning ? <button className={primary} disabled={pending || !valid} onClick={plan}>변경 미리보기</button>
              : !scan ? <button className={primary} disabled={pending || !keys.length} onClick={inspect}>검사하기</button>
                : !issues && group && <button className={primary} disabled={pending} onClick={plan}>합치기 미리보기</button>}
        </footer>
      </div>
    </Dialog>
    {confirm && preview?.removal && <CardRemovalDialog action="delete" detail={preview.removal} decide={approved => {
      setConfirm(false)
      if (approved) void apply()
    }} />}
  </>
}
