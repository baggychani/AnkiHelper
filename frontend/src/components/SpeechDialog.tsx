import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ArrowRight, AudioLines, Check, ChevronDown, LoaderCircle, Pause, TriangleAlert } from 'lucide-react'
import { request, type NoteType, type ToolInput, type Workspace } from '../api'
import { Dialog } from './Dialog'
import { HoldButton } from './HoldButton'
import { Review, type Preview } from './AttachmentReview'
import { ConnectionBar, ConnectionForm, type Connection } from './SpeechConnection'
import { Disclosure } from './SpeechParts'
import { SpeechProgress } from './SpeechProgress'
import { SpeechSettings } from './SpeechSettings'
import { speedLabel } from './speechLabels'
import type { SpeechChoice, Voice } from './speechProfiles'
import { policies } from './speechStyles'

type Progress = { remaining: number; done: number; failed: number; errors: string[]; current?: string; recent?: { text: string; name: string }[] }
type Props = { noteType: NoteType; tool: ToolInput; onCancel: () => void; onChange: (next: Workspace) => void }

const secondary = 'inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-45'
const primary = 'inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:bg-indigo-300'
const steps = ['설정', '확인', '생성'] as const

function Stepper({ current }: { current: number }) {
  return <ol aria-label="진행 단계" className="flex shrink-0 items-center gap-1.5 text-xs font-medium">
    {steps.map((name, index) => {
      const state = index < current ? 'done' : index === current ? 'current' : 'todo'
      return <li key={name} aria-current={state === 'current' ? 'step' : undefined} className="flex items-center gap-1.5">
        {index > 0 && <span aria-hidden className={`h-px w-5 transition-colors duration-300 ${index <= current ? 'bg-indigo-300' : 'bg-slate-200'}`} />}
        <span className={`grid size-5 place-items-center rounded-full text-[11px] transition-colors duration-300 ${state === 'todo' ? 'bg-slate-100 text-slate-400' : state === 'current' ? 'bg-indigo-600 text-white' : 'bg-indigo-100 text-indigo-700'}`}>
          {state === 'done' ? <Check size={12} strokeWidth={3} /> : index + 1}
        </span>
        <span className={state === 'todo' ? 'text-slate-400' : state === 'current' ? 'text-slate-900' : 'text-indigo-700'}>{name}</span>
      </li>
    })}
  </ol>
}

function Stat({ label, value, note, tone = 'plain' }: { label: string; value: string; note?: string; tone?: 'plain' | 'accent' }) {
  return <div className="rounded-xl border border-slate-200 px-4 py-3">
    <p className="text-xs font-medium text-slate-500">{label}</p>
    <p className={`mt-1 text-2xl font-semibold tabular-nums ${tone === 'accent' ? 'text-indigo-700' : 'text-slate-900'}`}>{value}</p>
    <p className="mt-0.5 h-4 text-xs text-slate-500">{note}</p>
  </div>
}

export function SpeechDialog({ noteType: item, tool, onCancel, onChange }: Props) {
  const base = `/api/note-types/${item.id}/attachments/`
  const post = useCallback(<T,>(action: string, payload: object): Promise<T> =>
    request<T>(base + action, { method: 'POST', body: JSON.stringify(payload) }), [base])
  // Azure 연결
  const [connection, setConnection] = useState<Connection>()
  const [voices, setVoices] = useState<Voice[]>([])
  const [loadError, setLoadError] = useState('')
  const [editing, setEditing] = useState(false)
  const [region, setRegion] = useState('koreacentral')
  const keyRef = useRef('')
  const [keyLength, setKeyLength] = useState(0)
  const [formError, setFormError] = useState('')
  const [confirmDisconnect, setConfirmDisconnect] = useState(false)
  // 작업
  const [choice, setChoice] = useState<SpeechChoice>()
  const [plan, setPlan] = useState<Preview>()
  const [progress, setProgress] = useState<Progress>()
  const [showList, setShowList] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [running, setRunning] = useState(false)
  const [pausing, setPausing] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const elapsedMs = useRef(0)
  const panel = useRef<HTMLDivElement>(null)
  const pause = useRef(false)

  const loadVoices = useCallback(async () => {
    setLoadError('')
    const saved = await request<Connection>('/api/speech/settings')
    setConnection(saved)
    if (saved.region) setRegion(saved.region)
    if (saved.configured) setVoices(await request<Voice[]>('/api/speech/voices'))
  }, [])
  useEffect(() => {
    let active = true
    loadVoices().catch(err => { if (active) setLoadError(err instanceof Error ? err.message : 'Azure 설정을 읽지 못했습니다.') })
    return () => { active = false; keyRef.current = '' }
  }, [loadVoices])

  const clearKey = () => { keyRef.current = ''; setKeyLength(0) }
  const showForm = !!connection && (!connection.configured || editing)
  const loading = !loadError && (!connection || connection.configured && !voices.length && !showForm)
  // 불러오는 동안 포커스가 아래 버튼에 남지 않게 창 자체로 옮긴다.
  useEffect(() => { if (!loading) panel.current?.focus() }, [loading])
  const generating = !!plan && (running || !!progress)
  const step = !plan ? 0 : !generating ? 1 : 2
  const complete = !!plan && (plan.tasks === 0 || progress?.remaining === 0)
  const ready = !!plan && complete && plan.updated > 0 && (!progress?.failed || progress.done > 0 ||
    plan.entries.some(e => e.reason === '기존 파일 재사용'))
  const target = choice ? item.fields[choice.target]?.name : undefined
  const skipped = plan ? plan.entries.filter(e => e.status !== 'ready').length : 0

  async function perform(task: () => Promise<void>, onError = setError) {
    if (busy) return
    setBusy(true)
    onError('')
    try { await task() }
    catch (err) { onError(err instanceof Error ? err.message : '작업을 완료하지 못했습니다.') }
    finally { setBusy(false); setRunning(false) }
  }

  const connect = () => perform(async () => {
    if (!keyLength || !region) return
    const saved = await request<Connection>('/api/speech/settings', {
      method: 'PUT', body: JSON.stringify({ region, key: keyRef.current.trim() }),
    })
    clearKey()
    setConnection(saved)
    setVoices([])
    // 키가 실제로 동작하는지 음성 목록으로 확인한 뒤에 설정 화면으로 돌아간다.
    setVoices(await request<Voice[]>('/api/speech/voices'))
    setEditing(false)
  }, setFormError)
  const disconnect = () => perform(async () => {
    setConnection(await request<Connection>('/api/speech/settings', { method: 'DELETE' }))
    setVoices([])
    setChoice(undefined)
    setConfirmDisconnect(false)
    setEditing(false)
    clearKey()
  }, setFormError)

  const review = () => perform(async () => {
    if (!choice) return
    const { source, target, policy, prefix, label, group, voice, rate, gender } = choice
    const next = await post<Preview>('preview', { rows: tool.rows, kind: 'speech', source, target, policy, prefix, label, group, voice, rate, gender })
    setPlan(next)
    setShowList(false)
    elapsedMs.current = 0
    setElapsed(0)
  })

  useEffect(() => {
    if (!running) return
    const start = performance.now()
    const tick = () => setElapsed((elapsedMs.current + performance.now() - start) / 1000)
    const timer = window.setInterval(tick, 1000)
    return () => {
      window.clearInterval(timer)
      tick()
      elapsedMs.current += performance.now() - start
    }
  }, [running])

  const run = (retry = false) => perform(async () => {
    if (!plan) return
    setRunning(true)
    setPausing(false)
    pause.current = false
    const args = { token: plan.token }
    let snapshot: Progress = retry ? await post<Progress>('retry', args)
      : progress ?? { done: 0, failed: 0, remaining: plan.tasks, errors: [], current: plan.current }
    setProgress(snapshot)
    let consecutive = 0
    while (!pause.current && snapshot.remaining > 0) {
      const next: Progress = await post<Progress>('step', args)
      consecutive = next.failed > snapshot.failed ? consecutive + 1 : 0
      setProgress(next)
      snapshot = next
      if (consecutive >= 3 && next.remaining > 0) {
        setError('연속으로 실패해 멈췄습니다. 연결을 확인한 뒤 계속하세요.')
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

  const hint = !loading && !loadError && !showForm && !choice ? '넣을 필드를 선택하세요.' : ''
  const scope = ({ selected: '선택한 노트', filtered: '필터 결과', all: '전체 노트' })[tool.scope]

  let footer: ReactNode
  if (confirmDisconnect) footer = <>
    <p className="mr-auto text-[13px] text-slate-700">저장된 키를 이 PC에서 지울까요?</p>
    <button className={secondary} disabled={busy} onClick={() => setConfirmDisconnect(false)}>취소</button>
    <button className={primary.replace(/indigo/g, 'rose')} disabled={busy} onClick={disconnect}>연결 끊기</button>
  </>
  else if (confirmDiscard) footer = <>
    <p className="mr-auto text-[13px] text-slate-700">만든 음성을 버리고 닫을까요? 사용한 Azure 사용량은 되돌릴 수 없습니다.</p>
    <button className={secondary} disabled={busy} onClick={() => setConfirmDiscard(false)}>돌아가기</button>
    <button className={secondary} disabled={busy} onClick={() => dismiss()}>버리고 닫기</button>
  </>
  else if (showForm) footer = <>
    {connection?.configured && <div className="mr-auto flex">
      <HoldButton label="연결 끊기" disabled={busy} onConfirm={() => void disconnect()} onTap={() => setConfirmDisconnect(true)} />
    </div>}
    <button className={secondary + (connection?.configured ? '' : ' ml-auto')} disabled={busy}
      onClick={() => connection?.configured ? (clearKey(), setFormError(''), setEditing(false)) : dismiss()}>
      {connection?.configured ? '돌아가기' : '닫기'}</button>
    <button className={primary} disabled={busy || !keyLength || !region} onClick={connect}>
      {busy && <LoaderCircle size={14} className="animate-spin" />}{busy ? '확인 중…' : '연결'}</button>
  </>
  else if (step === 0) footer = <>
    <p role="status" className="mr-auto text-[13px] text-amber-800">{hint}</p>
    <button className={secondary} disabled={busy} onClick={() => dismiss()}>취소</button>
    <button className={primary} disabled={busy || !choice} onClick={review}>
      {busy ? <LoaderCircle size={14} className="animate-spin" /> : null}요약 보기<ArrowRight size={15} /></button>
  </>
  else if (step === 1) footer = <>
    <button className={secondary + ' mr-auto'} disabled={busy} onClick={() => dismiss(true)}><ArrowLeft size={15} />설정으로</button>
    <button className={secondary} disabled={busy} onClick={() => dismiss()}>취소</button>
    {complete
      ? <button className={primary} disabled={busy || !ready} onClick={apply}>노트 {plan!.updated.toLocaleString()}개에 넣기</button>
      : <button className={primary} disabled={busy} onClick={() => void run()}>
        <AudioLines size={15} />음성 {plan!.tasks.toLocaleString()}개 {plan!.characters ? '만들기' : '준비'}</button>}
  </>
  else footer = running
    ? <button className={secondary + ' ml-auto'} disabled={pausing} onClick={() => { pause.current = true; setPausing(true) }}>
      <Pause size={14} />{pausing ? '멈추는 중…' : '일시 정지'}</button>
    : <>
      <button className={secondary + ' mr-auto'} disabled={busy} onClick={() => dismiss()}>{progress?.done ? '버리고 닫기' : '닫기'}</button>
      {!complete && <button className={primary} disabled={busy} onClick={() => void run()}>계속하기</button>}
      {complete && !!progress?.failed && <button className={secondary} disabled={busy} onClick={() => void run(true)}>실패 {progress.failed.toLocaleString()}개 다시 시도</button>}
      {ready && <button className={primary} disabled={busy} onClick={apply}>
        {progress?.failed ? `성공한 노트만 넣기` : `노트 ${plan!.updated.toLocaleString()}개에 넣기`}</button>}
    </>

  return <Dialog label="Azure TTS" onDismiss={busy ? undefined : () => {
    if (confirmDiscard) setConfirmDiscard(false)
    else if (confirmDisconnect) setConfirmDisconnect(false)
    else dismiss()
  }}>
    <div ref={panel} tabIndex={-1} className="flex h-[min(680px,calc(100vh-32px))] outline-none w-full max-w-[760px] flex-col overflow-hidden rounded-[22px] bg-white text-sm text-slate-900 shadow-2xl">
      <header className="flex shrink-0 items-center gap-3 border-b border-slate-100 px-6 py-4">
        <AudioLines size={21} aria-hidden className="shrink-0 text-indigo-600" />
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold">Azure TTS</h2>
          <p className="truncate text-xs text-slate-500">{item.name} · {scope} {tool.rows.length.toLocaleString()}개</p>
        </div>
        <Stepper current={showForm || loading ? 0 : step} />
      </header>
      {step === 0 && connection?.configured && !showForm &&
        <ConnectionBar connection={connection} disabled={busy} onEdit={() => { setFormError(''); setEditing(true) }} />}

      <div className="relative min-h-0 flex-1 overflow-y-auto px-6 py-5 [scrollbar-gutter:stable]">
        {loading && <div role="status" className="grid h-full place-items-center text-slate-500">
          <span className="inline-flex items-center gap-2"><LoaderCircle size={16} className="animate-spin" />Azure 연결 확인 중…</span>
        </div>}
        {!showForm && loadError && <div role="alert" className="grid h-full place-items-center">
          <div className="max-w-sm space-y-3 text-center">
            <TriangleAlert className="mx-auto text-amber-500" size={22} />
            <p className="text-slate-700">{loadError}</p>
            <div className="flex justify-center gap-2">
              <button className={secondary} onClick={() => { setLoadError(''); setConnection(undefined); void loadVoices().catch(err => setLoadError(err.message)) }}>다시 시도</button>
              <button className={secondary} onClick={() => { setLoadError(''); setConnection(c => ({ configured: false, region: '', ...c })); setEditing(true) }}>키 바꾸기</button>
            </div>
          </div>
        </div>}
        {showForm && <div className="speech-step">
          <ConnectionForm connection={connection!} region={region} setRegion={setRegion} keyRef={keyRef}
            keyLength={keyLength} setKeyLength={setKeyLength} onSubmit={connect} error={formError} />
        </div>}
        {!showForm && !loadError && connection?.configured && voices.length > 0 && <fieldset disabled={busy} hidden={step !== 0} className="speech-step min-w-0">
          <SpeechSettings item={item} rows={tool.rows} base={base} voices={voices} onChoice={setChoice} onBusy={setBusy} hidden={!!plan} />
        </fieldset>}
        {plan && step === 1 && choice && <div className="speech-step space-y-5">
          <div className="grid grid-cols-3 gap-3">
            <Stat label="만들 음성" tone="accent" value={`${plan.tasks.toLocaleString()}개`}
              note={plan.cached ? `미리 들은 음성 ${plan.cached}개 재사용` : undefined} />
            <Stat label="건너뛸 노트" value={`${skipped.toLocaleString()}개`} note={skipped ? '이미 음성이 있거나 원문이 비어 있음' : undefined} />
            <Stat label="Azure로 보낼 글자" value={`${plan.characters.toLocaleString()}자`} note={plan.characters ? '요금제에 따라 비용 발생' : '새로 보낼 글자 없음'} />
          </div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 rounded-xl bg-slate-50 px-4 py-3 text-[13px]">
            <dt className="text-slate-500">필드</dt><dd className="text-slate-900">{item.fields[choice.source]?.name} → {target}</dd>
            <dt className="text-slate-500">이미 내용이 있으면</dt><dd className="text-slate-900">{policies.find(([value]) => value === choice.policy)?.[1]}</dd>
            <dt className="text-slate-500">음성</dt><dd className="text-slate-900">{choice.display} · {speedLabel(choice.rate)}</dd>
          </dl>
          <div>
            <button type="button" aria-expanded={showList} aria-controls="speech-plan-list" onClick={() => setShowList(!showList)}
              className="inline-flex items-center gap-1 rounded-md py-1 text-[13px] font-medium text-slate-600 hover:text-indigo-700">
              <ChevronDown size={15} className="transition-transform duration-200" style={{ transform: showList ? 'rotate(180deg)' : undefined }} />
              노트별 목록 {plan.entries.length.toLocaleString()}개</button>
            <Disclosure open={showList} id="speech-plan-list"><div className="space-y-3 pt-3"><Review plan={plan} speech /></div></Disclosure>
          </div>
        </div>}
        {plan && step === 2 && <div className="speech-step">
          <SpeechProgress total={plan.tasks} progress={progress ?? { done: 0, remaining: plan.tasks, failed: 0, errors: [], current: plan.current }}
            token={plan.token} base={base} running={running} elapsed={elapsed}>
            <Review plan={plan} speech />
          </SpeechProgress>
        </div>}
      </div>

      {error && <p role="alert" className="shrink-0 break-all border-t border-amber-100 bg-amber-50 px-6 py-2 text-[13px] text-amber-950">{error}</p>}
      <footer className="flex min-h-[64px] shrink-0 items-center justify-end gap-2 border-t border-slate-100 bg-slate-50/80 px-6 py-3">
        {footer}
      </footer>
    </div>
  </Dialog>
}
