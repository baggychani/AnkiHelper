import { useRef, useState } from 'react'
import { open } from '@tauri-apps/plugin-dialog'
import { Paperclip, Pause } from 'lucide-react'
import { request, type NoteType, type ToolInput, type Workspace } from '../api'
import { Dialog } from './Dialog'
import { Review, type Preview } from './AttachmentReview'
import { SpeechDialog } from './SpeechDialog'

type Progress = { remaining: number; done: number; failed: number; errors: string[] }
type Props = { noteType: NoteType; tool: ToolInput; onCancel: () => void; onChange: (next: Workspace) => void }
const button = 'rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-45'
const primary = 'rounded-lg bg-indigo-600 px-4 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-45'
const box = 'mt-1 block w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-sm outline-indigo-500'

export function AttachmentDialog(props: Props) {
  return props.tool.kind === 'speech' ? <SpeechDialog {...props} /> : <FolderDialog {...props} />
}

function FolderDialog({ noteType: item, tool, onCancel, onChange }: Props) {
  const [kind, setKind] = useState('audio')
  const [source, setSource] = useState(0)
  const [target, setTarget] = useState(() => item.fields.find(f => /^(음성|발음파일|audio|sound|tts)$/i.test(f.name))?.order ?? -1)
  const [folder, setFolder] = useState('')
  const [prefix, setPrefix] = useState('')
  const [suffix, setSuffix] = useState('')
  const [ignoreCase, setIgnoreCase] = useState(false)
  const [policy, setPolicy] = useState('empty')
  const [plan, setPlan] = useState<Preview>()
  const [progress, setProgress] = useState<Progress>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [running, setRunning] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const [pausing, setPausing] = useState(false)
  const pause = useRef(false)
  const base = `/api/note-types/${item.id}/attachments/`
  const post = <T,>(action: string, payload: object): Promise<T> =>
    request<T>(base + action, { method: 'POST', body: JSON.stringify(payload) })
  const options = item.fields.map(f => <option key={f.order} value={f.order}>{f.name}</option>)
  const valid = target >= 0 && (target !== source || policy === 'append') && !!folder
  const complete = plan && (plan.tasks === 0 || progress?.remaining === 0)
  const ready = plan && complete && plan.updated > 0 && (!progress?.failed || progress.done > 0)

  async function perform(task: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await task() }
    catch (err) { setError(err instanceof Error ? err.message : '작업을 완료하지 못했습니다.') }
    finally { setBusy(false); setRunning(false) }
  }

  const preview = () => perform(async () => {
    setPlan(await post<Preview>('preview', { rows: tool.rows, kind, source, target, policy, prefix, folder, suffix, ignore_case: ignoreCase }))
  })

  const run = (retry = false) => perform(async () => {
    if (!plan) return
    setRunning(true)
    setPausing(false)
    pause.current = false
    const args = { token: plan.token }
    let snapshot = retry ? await post<Progress>('retry', args) : progress
    if (retry) setProgress(snapshot)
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
  const mapping = [item.fields[source]?.name, item.fields[target]?.name].join(' → ')
  return <Dialog label="폴더에서 미디어 연결" onDismiss={busy ? undefined : () => {
    if (confirmDiscard) setConfirmDiscard(false)
    else dismiss()
  }}>
    <div className="flex max-h-[calc(100vh-32px)] w-full max-w-4xl flex-col overflow-hidden rounded-[22px] bg-white text-sm shadow-2xl">
      <header className="flex items-center gap-3 border-b border-slate-100 px-6 py-4">
        <Paperclip size={21} aria-hidden className="shrink-0 text-indigo-600" />
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold">폴더에서 미디어 연결{plan && ' · 연결 미리보기'}</h2>
          <p className="truncate text-xs text-slate-500">{item.name} · {({ selected: '선택한 노트', filtered: '필터 결과', all: '전체 노트' })[tool.scope]} {tool.rows.length.toLocaleString()}개
            {plan && ' · ' + mapping}</p>
        </div>
      </header>
      <div className="min-h-0 space-y-4 overflow-y-auto p-5 [scrollbar-gutter:stable]">
        <fieldset disabled={busy} hidden={!!plan} className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <select aria-label="미디어 종류" className={button} value={kind} onChange={e => { setKind(e.target.value); setTarget(-1) }}>
              <option value="audio">음성</option><option value="image">이미지</option>
            </select>
            <button className={button} onClick={() => void perform(async () => {
              const path = await open({ directory: true, multiple: false })
              if (typeof path === 'string') setFolder(path)
            })}>폴더 선택</button>
            <span className="min-w-0 flex-1 break-all text-xs text-slate-600">{folder || '선택한 폴더 바로 아래의 파일을 비교합니다.'}</span>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <label>파일명 기준 필드<select className={box} value={source} onChange={e => setSource(Number(e.target.value))}>{options}</select></label>
            <label>넣을 필드<select className={box} value={target} onChange={e => setTarget(Number(e.target.value))}>
              <option value="-1">필드 선택</option>{options}</select></label>
            <label>기존 내용<select className={box} value={policy} onChange={e => setPolicy(e.target.value)}>
              <option value="empty">빈칸만 채우기</option>
              <option value="append">기존 내용 뒤에 추가</option>
            </select></label>
          </div>
          {target === source && policy !== 'append' && <p role="alert">같은 필드에는 ‘기존 내용 뒤에 추가’를 선택하세요.</p>}
          <div className="grid grid-cols-2 gap-3">
            <label>파일명 접두사<input className={box} value={prefix} onChange={e => setPrefix(e.target.value)} placeholder="예: word_" /></label>
            <label>파일명 접미사<input className={box} value={suffix} onChange={e => setSuffix(e.target.value)} placeholder="예: _01" /></label>
          </div>
          <p className="text-slate-600">예상 파일명 · {prefix}apple{suffix}{kind === 'image' ? '.png' : '.mp3'} (확장자 제외 일치)</p>
          <label className="flex items-center gap-2"><input type="checkbox" className="size-4 accent-indigo-600" checked={ignoreCase}
            onChange={e => setIgnoreCase(e.target.checked)} />대소문자 무시</label>
          <p className="text-xs text-slate-600">여러 파일이 일치하는 노트는 건너뜁니다. 기존 파일과 이름이 같아도 내용이 다르면 새 이름으로 넣습니다.</p>
        </fieldset>
        {plan && <>
          <div className="rounded-xl bg-slate-50 p-4 leading-6">
            <p>연결할 노트 {plan.updated.toLocaleString()}개 · 가져올 파일 {plan.tasks.toLocaleString()}개</p>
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
            <p className="mr-auto">준비한 파일을 버릴까요?</p>
            <button className={button} disabled={busy} onClick={() => setConfirmDiscard(false)}>계속 편집</button>
            <button className={button} disabled={busy} onClick={() => dismiss()}>버리고 닫기</button>
          </> : running ? <button className={button + ' inline-flex items-center gap-2'} disabled={pausing} onClick={() => { pause.current = true; setPausing(true) }}>
            <Pause size={14} />{pausing ? '일시 정지 중…' : '일시 정지'}</button> : <>
            {plan && !progress?.done && <button className={button} disabled={busy} onClick={() => dismiss(true)}>조건 수정</button>}
            <button className={button} disabled={busy} onClick={() => dismiss()}>취소</button>
            {!plan && <button className={primary} disabled={busy || !valid} onClick={preview}>연결 미리보기</button>}
            {plan && !complete && <button className={primary} disabled={busy} onClick={() => void run()}>{progress ? '계속하기' : '파일 준비'}</button>}
            {complete && !!progress?.failed && <button className={button} disabled={busy} onClick={() => void run(true)}>실패한 파일만 재시도</button>}
            {ready && <button className={primary} disabled={busy} onClick={apply}>단어장에 반영</button>}
          </>}
        </div>
      </footer>
    </div>
  </Dialog>
}
