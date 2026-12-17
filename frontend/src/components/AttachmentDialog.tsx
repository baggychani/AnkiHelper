import { useMemo, useRef, useState } from 'react'
import { open } from '@tauri-apps/plugin-dialog'
import { AudioLines, Paperclip } from 'lucide-react'
import { request, type NoteType, type ToolInput, type Workspace } from '../api'
import { Dialog } from './Dialog'
import { SpeechSettings, type Voice } from './SpeechSettings'

type Entry = { row: number; text: string; name: string; status: 'ready' | 'missing' | 'ambiguous' | 'skip'; reason: string }
type Preview = { token: string; entries: Entry[]; unused: string[]; updated: number; tasks: number; characters: number }
type Progress = { remaining: number; done: number; failed: number; errors: string[] }
type Props = { noteType: NoteType; tool: ToolInput; onCancel: () => void; onChange: (next: Workspace) => void }
const labels = { ready: '연결 예정', missing: '누락', ambiguous: '여러 파일 일치', skip: '건너뜀', unused: '미연결 파일' }
const button = 'rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-45'
const primary = 'rounded-lg bg-indigo-600 px-4 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-45'
const box = 'mt-1 block w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-sm outline-indigo-500'
const pageSize = 30

function Review({ plan }: { plan: Preview }) {
  const [filter, setFilter] = useState<keyof typeof labels>(() =>
    plan.entries.find(e => e.status === 'ready')?.status ?? plan.entries[0]?.status ?? 'unused')
  const [page, setPage] = useState(0)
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
      {(Object.keys(labels) as (keyof typeof labels)[]).map(key =>
        !!groups[key].length && <button key={key} aria-pressed={filter === key} onClick={() => { setFilter(key); setPage(0) }}
          className="rounded-lg border px-2.5 py-1.5 text-xs aria-pressed:border-indigo-600 aria-pressed:bg-indigo-50 aria-pressed:underline">
          {labels[key]} {groups[key].length.toLocaleString()}
        </button>)}
      {pages > 1 && <div className="ml-auto flex items-center gap-2">
        <button className={button} disabled={!page} onClick={() => setPage(page - 1)}>이전</button>
        {page + 1} / {pages}
        <button className={button} disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>다음</button>
      </div>}
    </div>
    {filter === 'unused' ? <ul className="list-inside list-disc break-all">{groups.unused.slice(start, start + pageSize).map(n => <li key={n}>{n}</li>)}</ul>
      : <table className="w-full table-fixed text-left text-sm [overflow-wrap:anywhere]" aria-label="미디어 연결 미리보기">
        <thead className="bg-slate-50 text-xs"><tr><th className="w-16 p-2">행</th><th>원문</th><th>파일명</th><th>처리 내용</th></tr></thead>
        <tbody>{groups[filter].slice(start, start + pageSize).map(e => <tr key={e.row} className="border-b align-top [&>td]:p-2">
          <td>{e.row}</td><td>{e.text}</td><td>{e.name || '—'}</td><td>{e.reason}</td>
        </tr>)}</tbody>
      </table>}
  </>
}

export function AttachmentDialog({ noteType: item, tool, onCancel, onChange }: Props) {
  const speech = tool.kind === 'speech'
  const title = speech ? 'Azure TTS' : '폴더에서 미디어 연결'
  const [kind, setKind] = useState(speech ? 'speech' : 'audio')
  const [source, setSource] = useState(0)
  const [target, setTarget] = useState(() => item.fields.find(f => /^(음성|발음파일|audio|sound|tts)$/i.test(f.name))?.order ?? -1)
  const [folder, setFolder] = useState('')
  const [prefix, setPrefix] = useState('')
  const [suffix, setSuffix] = useState('')
  const [ignoreCase, setIgnoreCase] = useState(false)
  const [policy, setPolicy] = useState('empty')
  const [label, setLabel] = useState(-1)
  const [group, setGroup] = useState('w')
  const [voice, setVoice] = useState<Voice>()
  const [rate, setRate] = useState(0)
  const [plan, setPlan] = useState<Preview>()
  const [progress, setProgress] = useState<Progress>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [running, setRunning] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const pause = useRef(false)
  const base = `/api/note-types/${item.id}/attachments/`
  const post = <T,>(action: string, payload: object): Promise<T> =>
    request<T>(base + action, { method: 'POST', body: JSON.stringify(payload) })
  const options = item.fields.map(f => <option key={f.order} value={f.order}>{f.name}</option>)
  const Icon = speech ? AudioLines : Paperclip
  const valid = target >= 0 && (target !== source || policy === 'append') && (speech ? !!voice : !!folder)
  const complete = plan && (plan.tasks === 0 || progress?.remaining === 0)
  const ready = plan && complete && plan.updated > 0 && (!progress?.failed || progress.done > 0 ||
    plan.entries.some(e => e.reason === '기존 파일 재사용'))

  async function perform(task: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await task() }
    catch (err) { setError(err instanceof Error ? err.message : '작업을 완료하지 못했습니다.') }
    finally { setBusy(false); setRunning(false) }
  }

  const preview = () => perform(async () => {
    const next = await post<Preview>('preview', {
      rows: tool.rows, kind, source, target, policy, prefix,
      ...(speech ? {
        label: label < 0 ? null : label, group, voice: voice?.name, rate,
        gender: voice?.gender === 'Female' ? 'f' : voice?.gender === 'Male' ? 'm' : 'x',
      } : { folder, suffix, ignore_case: ignoreCase }),
    })
    setPlan(next)
  })

  const run = (retry = false) => perform(async () => {
    if (!plan) return
    setRunning(true)
    pause.current = false
    const args = { token: plan.token }
    let snapshot = retry ? await post<Progress>('retry', args) : progress
    let consecutive = 0
    while (!pause.current && (snapshot?.remaining ?? plan.tasks) > 0) {
      const next: Progress = await post<Progress>('step', args)
      consecutive = next.failed > (snapshot?.failed ?? 0) ? consecutive + 1 : 0
      setProgress(next)
      snapshot = next
      if (consecutive >= 3 && next.remaining > 0) {
        setError('연속 오류로 일시 정지했습니다. 연결을 확인하고 계속하세요.')
        break
      }
    }
  })

  const dismiss = (back = false) => {
    if (busy) return
    if (progress?.done && !confirmDiscard) { setConfirmDiscard(true); return }
    void perform(async () => {
      if (plan) await post('cancel', { token: plan.token })
      if (!back) { onCancel(); return }
      setPlan(undefined)
      setProgress(undefined)
      setConfirmDiscard(false)
    })
  }
  const apply = () => perform(async () => {
    if (plan) onChange(await post<Workspace>('apply', { token: plan.token, allow_partial: !!progress?.failed }))
  })
  return <Dialog label={title} onDismiss={busy ? undefined : () => {
    if (confirmDiscard) setConfirmDiscard(false)
    else dismiss()
  }}>
    <div className="flex max-h-[calc(100vh-32px)] w-full max-w-4xl flex-col overflow-hidden rounded-[22px] bg-white text-sm shadow-2xl">
      <header className="flex items-center gap-3 border-b px-5 py-4">
        <Icon size={21} aria-hidden className="text-indigo-600" />
        <div className="min-w-0"><h2 className="text-lg">{title}{plan && ' · 연결 미리보기'}</h2>
          <p className="truncate text-xs text-slate-600">{item.name} · {({ selected: '선택한 노트', filtered: '필터 결과', all: '현재 유형 전체' })[tool.scope]} {tool.rows.length.toLocaleString()}개
            {plan && ` · ${item.fields[source]?.name} → ${item.fields[target]?.name}`}</p>
        </div>
      </header>
      <div className="min-h-0 space-y-4 overflow-y-auto p-5">
        <fieldset disabled={busy} hidden={!!plan} className="min-w-0 space-y-3">
          {!speech && <div className="flex flex-wrap items-center gap-2">
            <select aria-label="미디어 종류" className={button} value={kind} onChange={e => { setKind(e.target.value); setTarget(-1) }}>
              <option value="audio">음성</option><option value="image">이미지</option>
            </select>
            <button className={button} onClick={() => void perform(async () => {
              const path = await open({ directory: true, multiple: false })
              if (typeof path === 'string') setFolder(path)
            })}>폴더 선택</button>
            <span className="min-w-0 flex-1 break-all text-xs text-slate-600">{folder || '선택한 폴더 바로 아래의 파일을 비교합니다.'}</span>
          </div>}
          <div className="grid grid-cols-3 gap-3">
            <label>{speech ? '읽을 필드' : '파일명 기준 필드'}<select className={box} value={source} onChange={e => setSource(Number(e.target.value))}>{options}</select></label>
            <label>넣을 필드<select className={box} value={target} onChange={e => setTarget(Number(e.target.value))}>
              <option value="-1">필드 선택</option>{options}</select></label>
            <label>기존 내용<select className={box} value={policy} onChange={e => setPolicy(e.target.value)}>
              <option value="empty">빈칸만 채우기</option>
              <option value="append">기존 내용 뒤에 추가</option>
              {speech && <option value="refresh">빈칸 채우기 + 생성 음성 갱신</option>}
            </select></label>
          </div>
          {target === source && policy !== 'append' && <p role="alert">같은 필드에는 ‘기존 내용 뒤에 추가’를 선택하세요.</p>}
          {speech ? <>
            <div className="grid grid-cols-3 gap-3">
              <label>파일명 종류<select className={box} value={group} onChange={e => setGroup(e.target.value)}>
                <option value="w">단어 · w</option><option value="p">구 · p</option><option value="s">문장 · 날짜-행번호</option>
              </select></label>
              <label>파일명에 쓸 표기<select className={box} value={label} onChange={e => setLabel(Number(e.target.value))}>
                <option value="-1">원문 자동 로마자 변환</option>{options}
              </select></label>
              <label>파일명 접두사<input className={box} value={prefix} onChange={e => setPrefix(e.target.value)} placeholder="선택 사항" /></label>
            </div>
            <p className="rounded-lg bg-slate-50 p-3 text-xs leading-5 text-slate-600">
              파일명 예시 · {prefix}{group === 's' ? '261203-1_hi_f_mujhe-chaay.mp3' : group + '_hi_m_paise.mp3'}<br />
              로마자 표기는 파일명에만 씁니다. 원문·화자·속도가 같으면 기존 생성 파일을 재사용합니다.
              갱신은 이 앱에서 만든 음성 한 개만 든 칸에 적용하며 직접 녹음한 음성은 유지합니다.
            </p>
            <SpeechSettings voice={voice} onVoice={setVoice} rate={rate} onRate={setRate} onBusy={setBusy} />
          </> : <>
            <div className="grid grid-cols-2 gap-3">
              <label>파일명 접두사<input className={box} value={prefix} onChange={e => setPrefix(e.target.value)} placeholder="예: word_" /></label>
              <label>파일명 접미사<input className={box} value={suffix} onChange={e => setSuffix(e.target.value)} placeholder="예: _01" /></label>
            </div>
            <p className="text-slate-600">예상 파일명 · {prefix}apple{suffix}{kind === 'image' ? '.png' : '.mp3'} (확장자 제외 일치)</p>
            <label className="flex items-center gap-2"><input type="checkbox" className="size-4 accent-indigo-600" checked={ignoreCase}
              onChange={e => setIgnoreCase(e.target.checked)} />대소문자 무시</label>
            <p className="text-xs text-slate-600">여러 파일이 일치하는 노트는 건너뜁니다. 기존 파일과 이름이 같아도 내용이 다르면 새 이름으로 넣습니다.</p>
          </>}
        </fieldset>
        {plan && <>
          <div className="rounded-xl bg-slate-50 p-3 leading-6">
            <p>연결할 노트 {plan.updated.toLocaleString()}개 · {speech ? '새로 생성할 음성' : '가져올 파일'} {plan.tasks.toLocaleString()}개</p>
            {speech && plan.tasks > 0 && <p className="text-amber-950">새 음성의 원문 약 {plan.characters.toLocaleString()}자를 Azure로 전송합니다.
              화자 {voice?.name} · 속도 {rate}%. 요금제에 따라 비용이 발생할 수 있습니다.</p>}
          </div>
          <Review plan={plan} />
        </>}
      </div>
      <footer className="shrink-0 space-y-2 border-t bg-slate-50 px-5 py-3">
        {(running || progress) && plan && <div role="status" className="space-y-1">
          <progress className="block h-1.5 w-full accent-indigo-600" value={(progress?.done ?? 0) + (progress?.failed ?? 0)} max={plan.tasks} />
          <span>완료 {progress?.done ?? 0} · 실패 {progress?.failed ?? 0} · 남음 {progress?.remaining ?? plan.tasks}</span>
          {!!progress?.errors.length && <ul className="max-h-24 overflow-y-auto break-all text-xs text-amber-950">{progress.errors.map(e => <li key={e}>{e}</li>)}</ul>}
        </div>}
        {error && <p role="alert" className="break-all text-amber-950">{error}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          {confirmDiscard ? <>
            <p className="mr-auto">준비한 파일을 버릴까요?{speech && ' 생성한 음성의 사용량은 취소되지 않습니다.'}</p>
            <button className={button} disabled={busy} onClick={() => setConfirmDiscard(false)}>계속 편집</button>
            <button className={button} disabled={busy} onClick={() => dismiss()}>버리고 닫기</button>
          </> : running ? <button className={button} onClick={() => { pause.current = true }}>현재 작업 후 일시 정지</button> : <>
            {plan && !progress?.done && <button className={button} disabled={busy} onClick={() => dismiss(true)}>조건 수정</button>}
            <button className={button} disabled={busy} onClick={() => dismiss()}>취소</button>
            {!plan && <button className={primary} disabled={busy || !valid} onClick={preview}>연결 미리보기</button>}
            {plan && !complete && <button className={primary} disabled={busy} onClick={() => void run()}>
              {progress ? '계속하기' : speech ? 'Azure로 전송하고 음성 생성' : '파일 준비'}
            </button>}
            {complete && !!progress?.failed && <button className={button} disabled={busy} onClick={() => void run(true)}>실패한 파일만 재시도</button>}
            {ready && <button className={primary} disabled={busy} onClick={apply}>{progress?.failed ? '성공한 항목만 반영' : '단어장에 반영'}</button>}
          </>}
        </div>
      </footer>
    </div>
  </Dialog>
}
