import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AudioLines, ChevronDown, LoaderCircle, Play, Square } from 'lucide-react'
import { request } from '../api'

type Clip = { name: string; text: string }
type Props = {
  total: number
  progress?: { done: number; failed: number; remaining: number; errors: string[]; current?: string; recent?: Clip[] }
  running: boolean
  elapsed: number
  token: string
  base: string
  children: ReactNode
}

function duration(seconds: number) {
  const whole = Math.floor(seconds)
  const hours = Math.floor(whole / 3600)
  const minutes = Math.floor(whole / 60) % 60
  return hours ? `${hours}시간 ${minutes}분` : minutes ? `${minutes}분 ${whole % 60}초` : `${whole}초`
}

function RecentClips({ clips, token, base }: { clips: Clip[]; token: string; base: string }) {
  const player = useRef<HTMLAudioElement | null>(null)
  const [active, setActive] = useState<Clip>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => () => {
    player.current?.pause()
    player.current = null
  }, [])

  async function listen(clip: Clip) {
    player.current?.pause()
    player.current = null
    setError('')
    if (active?.name === clip.name) {
      setActive(undefined)
      return
    }
    const audio = new Audio()
    player.current = audio
    setActive(clip)
    setLoading(true)
    const finish = (message = '') => {
      if (player.current !== audio) return
      player.current = null
      setActive(undefined)
      setError(message)
    }
    try {
      const data = await request<{ audio: string }>(base + 'listen', {
        method: 'POST', body: JSON.stringify({ token, name: clip.name }),
      })
      if (player.current !== audio) return
      audio.onended = () => finish()
      audio.onerror = () => finish('음성을 재생하지 못했습니다.')
      audio.src = 'data:audio/mpeg;base64,' + data.audio
      await audio.play()
      if (player.current === audio) setLoading(false)
    } catch {
      finish('음성을 재생하지 못했습니다.')
    }
  }

  // Keep the stop control accessible as newer clips arrive.
  const recent = clips.slice(0, 3)
  if (active && !recent.some(item => item.name === active.name)) recent.splice(2, 1, active)
  return <section>
    <h3 className="mb-1 text-xs font-semibold text-slate-600">최근 생성한 음성</h3>
    {recent.map(clip => {
      const playing = active?.name === clip.name
      const Icon = playing ? loading ? LoaderCircle : Square : Play
      return <button type="button" key={clip.name} onClick={() => void listen(clip)}
        aria-label={`${clip.text} ${playing ? '재생 중지' : '재생'}`} title={clip.text}
        className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left text-slate-800 hover:bg-slate-50">
        <span className={`grid size-8 shrink-0 place-items-center rounded-full ${playing ? 'bg-indigo-600 text-white' : 'bg-indigo-50 text-indigo-600'}`}>
          <Icon aria-hidden size={14} className={playing && loading ? 'animate-spin' : 'fill-current'} />
        </span>
        <span dir="auto" className="truncate text-base leading-7">{clip.text}</span>
      </button>
    })}
    {error && <p role="alert" className="text-xs text-amber-900">{error}</p>}
  </section>
}

export function SpeechProgress({ total, progress, running, elapsed, token, base, children }: Props) {
  const [expanded, setExpanded] = useState(false)
  const { done = 0, failed = 0, remaining = total, errors = [], current, recent = [] } = progress ?? {}
  const processed = done + failed
  const percent = total ? Math.min(remaining ? 99 : 100, Math.round(100 * processed / total)) : 0
  const estimate = running && processed >= 2 && remaining > 0 && elapsed >= 1
    ? Math.ceil(elapsed * remaining / processed) : null

  return <div className="space-y-5">
    <div className="space-y-2.5 tabular-nums">
      <div className="flex items-baseline justify-between">
        <p className="text-slate-600">
          <span className="text-2xl font-semibold text-slate-900">{processed.toLocaleString()}</span>
          {' / '}{total.toLocaleString()}개 {failed ? '처리' : '완료'}
        </p>
        <span className="text-xl font-semibold text-indigo-600">{percent}%</span>
      </div>
      <div role="progressbar" aria-label="음성 생성 진행률" aria-valuenow={processed} aria-valuemax={total}
        className="h-2 overflow-hidden rounded-full bg-slate-100">
        <div className="h-full rounded-full bg-indigo-600 motion-safe:transition-[width]" style={{ width: percent + '%' }} />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
        {!!failed && <span>성공 {done.toLocaleString()}개</span>}
        {!!failed && <span className="font-semibold text-amber-900">실패 {failed.toLocaleString()}개</span>}
        {!!remaining && <span>남은 음성 {remaining.toLocaleString()}개</span>}
        <span className="ml-auto">경과 {duration(elapsed)}</span>
        {estimate !== null && <span>약 {duration(estimate)} 남음</span>}
      </div>
    </div>
    {!!remaining && current && <div className="rounded-xl bg-indigo-50/70 px-4 py-3">
      <h3 className="flex items-center gap-1.5 text-xs font-semibold text-indigo-700">
        <AudioLines aria-hidden size={15} />{running ? '생성 중' : '다음 원문'}
      </h3>
      <p dir="auto" className="mt-1 line-clamp-3 break-words text-lg leading-8 text-slate-900">{current}</p>
    </div>}
    {!!errors.length && <details className="rounded-xl bg-amber-50 px-4 py-3 text-amber-950">
      <summary className="cursor-pointer text-sm font-medium">실패한 이유 확인</summary>
      <ul className="mt-2 max-h-28 overflow-y-auto break-all text-xs leading-5">
        {errors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>
    </details>}
    {!!recent.length && <RecentClips key={token} clips={recent} token={token} base={base} />}
    <details className="group border-t border-slate-100 pt-3" onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary className="flex cursor-pointer list-none items-center gap-2 font-medium text-slate-600 hover:text-indigo-700">
        <ChevronDown aria-hidden size={16} className="group-open:rotate-180" />전체 작업 목록
      </summary>
      {expanded && <div className="mt-3 space-y-3">{children}</div>}
    </details>
  </div>
}
