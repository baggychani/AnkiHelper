import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, LoaderCircle, Play, RotateCcw, Square } from 'lucide-react'
import { request, type NoteType } from '../api'
import { Disclosure, Section } from './SpeechParts'
import { fieldClass, labelClass } from './speechStyles'
import { defaultSample } from './speechLabels'
import type { SpeechChoice, SpeechProfile } from './speechProfiles'

type Props = {
  item: NoteType
  rows: number[]
  choice: SpeechChoice
  locale: string
  base: string
  onBusy: (value: boolean) => void
  update: (change: Partial<SpeechProfile>) => void
  hidden: boolean
}

export function SpeechSample({ item, rows, choice, locale, base, onBusy, update, hidden }: Props) {
  const { source, voice, rate, label, group, prefix, gender } = choice
  // 파일명 예시는 원문이 있는 첫 번째 카드로 보여 준다.
  const row = useMemo(() => rows.find(row => {
    const raw = item.notes[row]?.[source] ?? ''
    return raw.replace(/\[sound:[^\]]+\]|<[^>]+>|&nbsp;/gi, '').trim()
  }), [item.notes, rows, source])
  const [custom, setCustom] = useState<string>()
  const [sample, setSample] = useState<{ row: number; text: string; name: string }>()
  const [naming, setNaming] = useState(false)
  const [issue, setIssue] = useState('')
  const [error, setError] = useState('')
  const [playing, setPlaying] = useState(false)
  const [loading, setLoading] = useState(false)
  const audio = useRef<HTMLAudioElement | null>(null)
  useEffect(() => {
    if (row == null || hidden) return
    let active = true
    setIssue('')
    const timer = window.setTimeout(() => {
      // Local formatting only. No synthesis and no change to the current job.
      void request<{ text: string; name: string }>(base + 'sample', {
        method: 'POST', body: JSON.stringify({
          kind: 'speech', rows: [row], source, target: source, policy: 'append', voice, gender, rate, group, label, prefix,
        }),
      }).then(result => {
        if (active) setSample({ row, ...result })
      }).catch(err => { if (active) setIssue(err.message) })
    }, 150)
    return () => { active = false; window.clearTimeout(timer) }
  }, [row, source, voice, rate, group, gender, prefix, label, base, hidden])

  const current = sample?.row === row ? sample : undefined
  const text = custom ?? defaultSample(locale)
  useEffect(() => {
    setError('')
    setPlaying(false)
    return () => { audio.current?.pause(); audio.current = null }
  }, [text, voice, rate, hidden])

  const listen = async () => {
    if (loading || !text.trim()) return
    if (playing) {
      audio.current?.pause()
      setPlaying(false)
      return
    }
    setError('')
    setLoading(true)
    onBusy(true)
    try {
      if (!audio.current) {
        const data = await request<{ audio: string }>('/api/speech/preview', {
          method: 'POST', body: JSON.stringify({ voice, rate, text: text.trim() }),
        })
        const player = new Audio('data:audio/mpeg;base64,' + data.audio)
        player.onended = () => { if (audio.current === player) setPlaying(false) }
        audio.current = player
      }
      audio.current.currentTime = 0
      await audio.current.play()
      setPlaying(true)
    } catch (err) {
      audio.current = null
      setError(err instanceof Error ? err.message : '음성을 재생하지 못했습니다.')
    } finally { setLoading(false); onBusy(false) }
  }

  return <>
    <Section title="미리 듣기">
      <div className="flex items-stretch gap-2">
        <div className="relative min-w-0 flex-1">
          <input aria-label="미리 들을 문장" dir="auto" className="block h-11 w-full min-w-0 rounded-lg border border-slate-200 bg-white pl-3 pr-9 text-base text-slate-900 outline-indigo-500"
            value={text} onChange={e => setCustom(e.target.value)} maxLength={300} placeholder="문장을 입력하세요"
            onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void listen() } }} />
          {custom !== undefined && <button type="button" aria-label="원래 문장으로" title="원래 문장으로"
            className="absolute right-2 top-1/2 grid size-6 -translate-y-1/2 place-items-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            onClick={() => setCustom(undefined)}><RotateCcw size={13} /></button>}
        </div>
        <button type="button" disabled={loading || !text.trim()} aria-label={playing ? '재생 정지' : '미리 듣기'}
          title="이 문장을 Azure로 보내 들어 봅니다 (사용량에 포함)"
          className="inline-flex h-11 w-[92px] shrink-0 items-center justify-center gap-1.5 rounded-lg bg-indigo-600 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          onClick={() => void listen()}>
          {loading ? <LoaderCircle size={15} className="animate-spin" /> : playing ? <Square fill="currentColor" size={12} /> : <Play fill="currentColor" size={13} />}
          {loading ? '준비 중' : playing ? '정지' : '듣기'}
        </button>
      </div>
      {error && <p role="alert" className="text-[13px] text-rose-700">{error}</p>}
    </Section>

    <Section title="파일명" aside={<button type="button" aria-expanded={naming} aria-controls="speech-file-name"
      className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
      onClick={() => setNaming(!naming)}>{naming ? '접기' : '파일명 설정'}
      <ChevronDown size={14} className="transition-transform duration-200" style={{ transform: naming ? 'rotate(180deg)' : undefined }} /></button>}>
      <p className="flex min-h-8 items-center rounded-lg bg-slate-50 px-3 font-mono text-[13px] text-slate-700" title="첫 번째 카드 기준 예시">
        <span className="truncate">{current?.name ?? '…'}</span>
      </p>
      <Disclosure open={naming} id="speech-file-name">
        <div className="grid grid-cols-3 gap-3 pt-1">
          <label className={labelClass}><span>파일명 종류</span><select className={fieldClass} value={group} onChange={e => update({ group: e.target.value as SpeechProfile['group'] })}>
            <option value="w">단어</option><option value="p">구</option><option value="s">문장</option>
          </select></label>
          <label className={labelClass}><span>파일명에 쓸 표기</span><select className={fieldClass} value={label ?? -1} onChange={e => update({ label: +e.target.value < 0 ? null : +e.target.value })}>
            <option value="-1">자동 로마자 변환</option>
            {item.fields.map(f => <option key={f.order} value={f.order}>{f.name}</option>)}
          </select></label>
          <label className={labelClass}><span>접두사</span><input className={fieldClass} value={prefix} onChange={e => update({ prefix: e.target.value })} placeholder="없음" /></label>
        </div>
      </Disclosure>
      {issue && <p role="alert" className="text-[13px] text-rose-700">{issue}</p>}
    </Section>
  </>
}
