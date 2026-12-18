import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, CircleHelp, Minus, Plus, RotateCcw } from 'lucide-react'
import type { NoteType } from '../api'
import { SpeechSample } from './SpeechSample'
import { Section } from './SpeechParts'
import { fieldClass, labelClass, policies } from './speechStyles'
import { speedLabel, voiceLabel } from './speechLabels'
import { chooseVoice, loadProfile, rememberProfile, type SpeechChoice, type SpeechProfile, type Voice } from './speechProfiles'

type Props = {
  item: NoteType
  rows: number[]
  base: string
  voices: Voice[]
  hidden: boolean
  onChoice: (choice?: SpeechChoice) => void
  onBusy: (busy: boolean) => void
}

const languages = new Intl.DisplayNames(['ko'], { type: 'language' })
const RATE_MIN = -50
const RATE_MAX = 50

function languageName(locale: string) {
  try { return languages.of(locale) ?? locale }
  catch { return languages.of(locale.split('-')[0]) ?? locale }
}

export function SpeechSettings({ item, rows, base, voices, hidden, onChoice, onBusy }: Props) {
  const [profile, setProfile] = useState(() => loadProfile(item))
  const { source, target, policy, rate } = profile
  const voice = useMemo(() => chooseVoice(voices, profile, item), [voices, profile, item])
  const peers = useMemo(() => voices.filter(v => v.locale === voice?.locale), [voices, voice])
  const locales = useMemo(() => [...new Set(voices.map(v => v.locale))]
    .map(code => ({ code, label: languageName(code) }))
    .sort((a, b) => a.label.localeCompare(b.label, 'ko')), [voices])
  const choice = useMemo<SpeechChoice | undefined>(() => voice && ({
    ...profile, voice: voice.name, display: voiceLabel(voice, peers),
    gender: voice.gender === 'Female' ? 'f' : voice.gender === 'Male' ? 'm' : 'x',
  }), [voice, profile, peers])
  const valid = target >= 0 && (target !== source || policy === 'append')
  useEffect(() => { onChoice(valid ? choice : undefined) }, [choice, valid, onChoice])

  function update(change: Partial<SpeechProfile>) {
    const next = { ...profile, voice: voice?.name ?? '', ...change }
    // 같은 필드에 넣을 때는 기존 내용을 지우지 않도록 '뒤에 추가'만 허용한다.
    if (next.target === next.source) next.policy = 'append'
    if (change.voice) localStorage.setItem('ankihelper:speech-voice', change.voice)
    setProfile(next)
    rememberProfile(item, next)
  }
  function switchSource(order: number) {
    if (voice) rememberProfile(item, { ...profile, voice: voice.name })
    const next = loadProfile(item, order)
    setProfile(next)
    rememberProfile(item, next)
  }
  function step(delta: number) {
    // 0.1× 단위로 맞춘다 (예전 5% 값도 가까운 칸으로).
    const next = Math.round((rate + delta) / 10) * 10
    update({ rate: Math.max(RATE_MIN, Math.min(RATE_MAX, next)) })
  }

  if (!voice || !choice) return null
  const options = item.fields.map(f => <option key={f.order} value={f.order}>{f.name}</option>)
  const same = target >= 0 && target === source
  const help = policies.find(([value]) => value === policy)?.[2]
  return <div className="space-y-5">
    <Section>
      <div className="grid grid-cols-[1fr_auto_1fr_1.1fr] items-end gap-x-2 gap-y-3">
        <label className={labelClass}><span>읽을 필드</span>
          <select className={fieldClass} value={source} onChange={e => switchSource(+e.target.value)}>{options}</select>
        </label>
        <ArrowRight aria-hidden className="mb-2.5 text-slate-400" size={16} />
        <label className={labelClass}><span>넣을 필드</span>
          <select className={fieldClass + (target < 0 || same && policy !== 'append' ? ' border-amber-400' : '')} value={target}
            onChange={e => update({ target: +e.target.value })} aria-invalid={target < 0 || same && policy !== 'append'}>
            <option value="-1">선택하세요</option>{options}
          </select>
        </label>
        <label className={labelClass + ' ml-2'}>
          <span className="flex items-center gap-1">이미 내용이 있으면
            <span title={help} aria-label={help} role="img" className="cursor-help text-slate-400"><CircleHelp size={13} aria-hidden /></span>
          </span>
          <select className={fieldClass} value={policy} onChange={e => update({ policy: e.target.value as SpeechProfile['policy'] })}>
            {policies.map(([value, title]) => <option key={value} value={value} disabled={same && value !== 'append'}>{title}</option>)}
          </select>
        </label>
      </div>
    </Section>

    <Section>
      <div className="grid grid-cols-[1fr_1fr_auto] items-end gap-3">
        <label className={labelClass}><span>언어</span>
          <select className={fieldClass} value={voice.locale} onChange={e => update({ voice: voices.find(v => v.locale === e.target.value)?.name })}>
            {locales.map(({ code, label }) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label className={labelClass}><span>화자</span>
          <select className={fieldClass} value={voice.name} onChange={e => update({ voice: e.target.value })}>
            {peers.map(v => <option key={v.name} title={v.display_name} value={v.name}>{voiceLabel(v, peers)}</option>)}
          </select>
        </label>
        <div className={labelClass}>
          <span id="speech-rate-label">속도</span>
          <div role="group" aria-labelledby="speech-rate-label" className="flex h-9 items-center rounded-lg border border-slate-200 bg-white">
            <button type="button" aria-label="느리게" className="grid h-full w-9 place-items-center rounded-l-lg text-slate-600 hover:bg-slate-50 disabled:opacity-30"
              disabled={rate <= RATE_MIN} onClick={() => step(-10)}><Minus size={15} /></button>
            <output aria-label="읽기 속도" className="min-w-14 flex-1 text-center text-sm font-semibold tabular-nums text-slate-900">{speedLabel(rate)}</output>
            <button type="button" aria-label="빠르게" className="grid h-full w-9 place-items-center rounded-r-lg text-slate-600 hover:bg-slate-50 disabled:opacity-30"
              disabled={rate >= RATE_MAX} onClick={() => step(10)}><Plus size={15} /></button>
            <button type="button" aria-label="기본 속도" title="기본 속도 1.0×"
              disabled={!rate} className="grid h-full w-8 place-items-center border-l border-slate-100 text-slate-500 hover:text-indigo-700 disabled:cursor-default disabled:text-slate-300 disabled:hover:text-slate-300"
              onClick={() => update({ rate: 0 })}><RotateCcw size={13} /></button>
          </div>
        </div>
      </div>
    </Section>

    <SpeechSample key={`${source}-${voice.locale}`} item={item} rows={rows} base={base} choice={choice}
      locale={voice.locale} onBusy={onBusy} update={update} hidden={hidden} />
  </div>
}
