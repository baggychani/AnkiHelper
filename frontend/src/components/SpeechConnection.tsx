import { useState, type MutableRefObject } from 'react'
import { ExternalLink, ShieldCheck } from 'lucide-react'
import { openUrl } from '@tauri-apps/plugin-opener'
import { fieldClass, labelClass } from './speechStyles'

export type Connection = { configured: boolean; region: string; key_tail?: string }

const PORTAL = 'https://portal.azure.com/#create/Microsoft.CognitiveServicesSpeechServices'
// Azure Speech 리소스 지역 (포털 '키 및 엔드포인트'의 위치/지역 값)
const REGIONS: [string, string[]][] = [
  ['아시아·태평양', ['koreacentral', 'japaneast', 'japanwest', 'eastasia', 'southeastasia', 'centralindia', 'jioindiawest', 'australiaeast']],
  ['미국', ['eastus', 'eastus2', 'centralus', 'northcentralus', 'southcentralus', 'westcentralus', 'westus', 'westus2', 'westus3']],
  ['유럽', ['westeurope', 'northeurope', 'uksouth', 'francecentral', 'germanywestcentral', 'italynorth', 'norwayeast', 'swedencentral', 'switzerlandnorth', 'switzerlandwest']],
  ['기타', ['canadacentral', 'brazilsouth', 'southafricanorth', 'uaenorth', 'qatarcentral']],
]
const KEY_OK = /^[A-Za-z0-9]{20,100}$/

/** 자물쇠: 키 형식이 맞으면 고리가 내려와 잠긴다. */
export function Lock({ locked, size = 16 }: { locked: boolean; size?: number }) {
  return <svg viewBox="0 0 16 16" width={size} height={size} aria-hidden className="speech-lock" data-locked={locked || undefined}>
    <path className="speech-lock-shackle" d="M5.2 7V5.2a2.8 2.8 0 0 1 5.6 0V7" />
    <rect x="3.4" y="7" width="9.2" height="7" rx="1.6" />
    <path d="M8 9.6v1.8" />
  </svg>
}

/** 저장된 키: 끝 4자리만 보여 준다. */
export function StoredKey({ tail }: { tail?: string }) {
  return <span className="inline-flex items-center gap-1.5 rounded-md bg-emerald-50 px-2 py-0.5 text-emerald-700" title="Windows 계정으로 암호화해 이 PC에 저장됨">
    <Lock locked size={14} />
    <code className="font-mono text-xs tracking-wider text-slate-700">•••• {tail || '••••'}</code>
  </span>
}

/** 연결 상태 한 줄: 지역 · 키 · [변경] */
export function ConnectionBar({ connection, onEdit, disabled }: { connection: Connection; onEdit: () => void; disabled: boolean }) {
  return <div className="flex shrink-0 items-center gap-3 border-b border-slate-100 bg-slate-50/70 px-6 py-2.5 text-[13px]">
    <span className="size-2 shrink-0 rounded-full bg-emerald-500" aria-hidden />
    <span className="font-medium text-slate-800">Azure 연결됨</span>
    <span className="text-slate-500">{connection.region}</span>
    <StoredKey tail={connection.key_tail} />
    <button type="button" className="ml-auto rounded-md px-2 py-1 font-medium text-indigo-700 hover:bg-indigo-50 disabled:opacity-40"
      disabled={disabled} onClick={onEdit}>키 바꾸기</button>
  </div>
}

/**
 * 키 칸은 붙여넣기·입력만 받는다. 실제 값은 ref에만 있고 화면·실행 취소 기록에는 점만 남는다.
 */
export function ConnectionForm({ connection, region, setRegion, keyRef, keyLength, setKeyLength, onSubmit, error }: {
  connection: Connection
  region: string
  setRegion: (region: string) => void
  keyRef: MutableRefObject<string>
  keyLength: number
  setKeyLength: (length: number) => void
  onSubmit: () => void
  error: string
}) {
  const [valid, setValid] = useState(false)
  const setKey = (value: string) => { keyRef.current = value; setKeyLength(value.length); setValid(KEY_OK.test(value)) }
  const known = REGIONS.some(([, list]) => list.includes(region))
  const locked = valid && keyLength > 0
  return <form className="mx-auto w-full max-w-md space-y-5 py-4" onSubmit={e => { e.preventDefault(); onSubmit() }}>
    <div>
      <h3 className="text-base font-semibold text-slate-900">{connection.configured ? '키 바꾸기' : 'Azure 연결'}</h3>
      <p className="mt-1 text-[13px] text-slate-500">Speech 리소스의 지역과 키를 입력하세요.</p>
    </div>
    <label className={labelClass}>
      <span>지역</span>
      <select className={fieldClass} value={region} onChange={e => setRegion(e.target.value)}>
        {region && !known && <option value={region}>{region}</option>}
        {REGIONS.map(([group, list]) => <optgroup key={group} label={group}>
          {list.map(name => <option key={name} value={name}>{name}</option>)}
        </optgroup>)}
      </select>
    </label>
    <label className={labelClass}>
      <span className="flex items-center justify-between">키
        <a href={PORTAL} target="_blank" rel="noreferrer"
          onClick={e => { e.preventDefault(); void openUrl(PORTAL).catch(() => window.open(PORTAL, '_blank', 'noopener')) }} className="inline-flex items-center gap-1 font-normal text-indigo-700 hover:underline">
          키 받기<ExternalLink size={12} aria-hidden /></a>
      </span>
      <span className={`flex items-center gap-2 rounded-lg border bg-white px-3 focus-within:border-indigo-400 focus-within:ring-2 focus-within:ring-indigo-100 ${locked ? 'border-emerald-300 text-emerald-600' : 'border-slate-200 text-slate-400'}`}>
        <Lock locked={locked} />
        <input aria-label="Azure Speech 키" className="speech-key min-w-0 flex-1 bg-transparent py-2 text-sm tracking-wider text-slate-900 outline-none placeholder:tracking-normal placeholder:text-slate-400"
          type="password" autoComplete="off" spellCheck={false} data-1p-ignore data-lpignore="true" draggable={false}
          placeholder={connection.configured ? `새 키 붙여넣기 (지금 •••• ${connection.key_tail || '••••'})` : '키 붙여넣기'}
          value={'•'.repeat(keyLength)}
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
            const input = e.currentTarget
            const caret = input.selectionStart ?? input.value.length
            const delta = keyRef.current.length - input.value.length
            const next = input.value.replace(/•/g, (_, i: number) => keyRef.current[i < caret ? i : i + delta] ?? '')
            setKey(next)
            input.value = '•'.repeat(next.length)
            input.setSelectionRange(caret, caret)
          }} />
      </span>
    </label>
    <p className="flex items-center gap-1.5 text-xs text-slate-500"><ShieldCheck size={14} aria-hidden className="text-emerald-600" />이 PC에만 암호화 저장 · APKG에 포함되지 않음</p>
    {error && <p role="alert" className="rounded-lg bg-amber-50 px-3 py-2 text-[13px] text-amber-950">{error}</p>}
    <button type="submit" hidden />
  </form>
}
