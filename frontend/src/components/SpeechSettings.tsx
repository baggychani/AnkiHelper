import { useEffect, useRef, useState } from 'react'
import { LockKeyhole } from 'lucide-react'
import { request } from '../api'

type Voice = { name: string; locale: string; display_name: string; gender: string }
type Settings = { configured: boolean; region: string }
type Props = {
  voice: Voice | undefined
  rate: number
  onVoice: (voice?: Voice) => void
  onRate: (rate: number) => void
  onBusy: (busy: boolean) => void
}

const input = 'block w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-sm outline-indigo-500'
const button = 'rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm hover:bg-indigo-50 disabled:opacity-50'
const languages = new Intl.DisplayNames(['ko'], { type: 'language' })
const favorite = 'ankihelper:speech-voice'

export function SpeechSettings({ voice, rate, onVoice, onRate, onBusy }: Props) {
  const [region, setRegion] = useState('')
  const key = useRef('')
  const [keyLength, setKeyLength] = useState(0)
  const setKey = (value: string) => {
    key.current = value
    setKeyLength(value.length)
  }
  const [configured, setConfigured] = useState(false)
  const [changing, setChanging] = useState(false)
  const [status, setStatus] = useState('저장된 설정 확인 중…')
  const [voices, setVoices] = useState<Voice[]>([])
  const [sample, setSample] = useState('')
  const [audio, setAudio] = useState('')
  const [warning, setWarning] = useState('')
  const [loadedRegion, setLoadedRegion] = useState('')

  useEffect(() => {
    let active = true
    request<Settings>('/api/speech/settings').then(saved => {
      if (active) {
        setRegion(saved.region)
        setLoadedRegion(saved.region)
        setConfigured(saved.configured)
        setChanging(!saved.configured)
      }
    }).catch(error => {
      if (active) { setWarning(error.message); setChanging(true) }
    }).finally(() => { if (active) setStatus('') })
    return () => { active = false; key.current = '' }
  }, [])

  const choose = (next?: Voice) => {
    setAudio('')
    onVoice(next)
    if (next) localStorage.setItem(favorite, next.name)
  }

  const perform = async (action: 'save' | 'clear' | 'load' | 'preview') => {
    if (status) return
    onBusy(true)
    setStatus(action === 'preview' ? '미리 듣기 생성 중…' : 'Azure 설정 확인 중…')
    setWarning('')
    try {
      if (action === 'preview') {
        const result = await request<{audio: string}>('/api/speech/preview', {
          method: 'POST', body: JSON.stringify({ text: sample, voice: voice?.name, rate }),
        })
        setAudio('data:audio/mpeg;base64,' + result.audio)
        return
      }
      choose(undefined)
      setVoices([])
      if (action === 'clear') {
        await request('/api/speech/settings', { method: 'DELETE' })
        setKey('')
        setRegion('')
        setLoadedRegion('')
        setChanging(true)
        setConfigured(false)
        return
      }
      if (action === 'save') {
        const saved = await request<Settings>('/api/speech/settings', {
          method: 'PUT', body: JSON.stringify({ region: region.trim(), key: key.current.trim() }),
        })
        setKey('')
        setRegion(saved.region)
        setLoadedRegion(saved.region)
        setConfigured(true)
        setChanging(false)
      }
      const list = await request<Voice[]>('/api/speech/voices')
      const previous = localStorage.getItem(favorite)
      setVoices(list)
      choose(list.find(v => v.name === previous) ?? list.find(v => v.locale === 'hi-IN') ?? list[0])
    } catch (caught) {
      setWarning(caught instanceof Error ? caught.message : 'Azure 연결을 확인하세요.')
    } finally {
      setStatus('')
      onBusy(false)
    }
  }
  const locales = [...new Set(voices.map(v => v.locale))]
  return <div className="space-y-3">
    {changing ? <section className="space-y-2 rounded-xl bg-slate-50 p-4">
      <div className="grid grid-cols-3 gap-3">
        <label>Azure 리소스 지역
          <input className={input} placeholder="koreacentral" autoComplete="off" value={region}
            onChange={e => setRegion(e.target.value)} />
        </label>
        <label className="col-span-2">Azure Speech 키
          <span className="relative block">
            <LockKeyhole aria-hidden size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input className={input + ' speech-key pl-9'} type="password" autoComplete="off" spellCheck={false}
              data-1p-ignore data-lpignore="true" draggable={false} placeholder="키를 붙여넣으세요" value={'•'.repeat(keyLength)}
              onCopy={e => e.preventDefault()} onCut={e => e.preventDefault()} onContextMenu={e => e.preventDefault()}
              onDragStart={e => e.preventDefault()} onDrop={e => e.preventDefault()}
              onKeyDown={e => {
                if (((e.ctrlKey || e.metaKey) && ['x', 'c'].includes(e.key.toLowerCase()))
                  || (e.shiftKey && e.key === 'Delete')) e.preventDefault()
              }}
              onPaste={e => {
                e.preventDefault()
                // The clipboard value never becomes the WebView's input value or undo buffer.
                const pasted = e.clipboardData.getData('text/plain').trim()
                if (pasted) setKey(pasted)
              }}
              onChange={e => {
                // Manual editing: preserve masked characters on each side of the caret.
                const field = e.currentTarget
                const caret = field.selectionStart ?? field.value.length
                const delta = key.current.length - field.value.length
                const next = field.value.replace(/•/g, (_, i: number) => key.current[i < caret ? i : i + delta] ?? '')
                setKey(next)
                field.value = '•'.repeat(next.length)
                field.setSelectionRange(caret, caret)
              }} />
          </span>
        </label>
      </div>
      <p className="text-xs leading-5 text-slate-600">키는 현재 Windows 계정으로 암호화해 이 컴퓨터에 저장합니다. APKG에 포함되지 않습니다.</p>
      <div className="flex gap-2">
        <button className={button} disabled={!keyLength || !region.trim()} onClick={() => void perform('save')}>저장하고 음성 목록 받기</button>
        {configured && <>
          <button className={button} onClick={() => { setKey(''); setRegion(loadedRegion); setChanging(false) }}>변경 취소</button>
          <button className={button} onClick={() => void perform('clear')}>저장한 키 지우기</button>
        </>}
      </div>
    </section> : configured && <div className="flex flex-wrap items-center gap-2">
      <span className="mr-auto inline-flex items-center gap-2 text-slate-600"><LockKeyhole aria-hidden size={15} />
        Azure Speech · {loadedRegion} · 키 저장됨</span>
      <button className={button} onClick={() => { setChanging(true); setWarning('') }}>키 설정</button>
      <button className={button} onClick={() => void perform('load')}>{voices.length ? '음성 목록 새로고침' : '음성 목록 받기'}</button>
    </div>}
    {!!status && <p role="status">{status}</p>}
    {warning && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-amber-950">{warning}</p>}
    {voice && !!voices.length && !changing && <>
      <div className="grid grid-cols-3 gap-3">
        <label>언어
          <select className={input} value={voice.locale} onChange={e => choose(voices.find(v => v.locale === e.target.value))}>
            {locales.map(code => <option key={code} value={code}>{languages.of(code)} · {code}</option>)}
          </select>
        </label>
        <label>화자
          <select className={input} value={voice.name} onChange={e => choose(voices.find(v => v.name === e.target.value))}>
            {voices.filter(v => v.locale === voice.locale).map(v =>
              <option key={v.name} value={v.name}>{v.display_name} · {v.gender === 'Female' ? '여성' : v.gender === 'Male' ? '남성' : v.gender}</option>)}
          </select>
        </label>
        <label>읽기 속도 {rate > 0 ? '+' : ''}{rate}%
          <input className="mt-3 block w-full accent-indigo-600" type="range" min="-50" max="50" step="5" value={rate}
            onChange={e => { onRate(Number(e.target.value)); setAudio('') }} />
        </label>
      </div>
      <div className="flex gap-2">
        <input aria-label="미리 들을 문장" className={input} value={sample} maxLength={300} placeholder="미리 들을 문장 입력 (최대 300자)"
          onChange={e => { setSample(e.target.value); setAudio('') }} />
        <button className={button + ' shrink-0'} disabled={!sample.trim()} onClick={() => void perform('preview')}>미리 듣기</button>
      </div>
      {audio && <audio aria-label="음성 미리 듣기" controls autoPlay src={audio} className="w-full" />}
      <p className="text-xs text-slate-600">미리 듣기를 누르면 입력한 문장을 Azure로 보내며 사용료가 발생할 수 있습니다.</p>
    </>}
  </div>
}

export type { Voice }
