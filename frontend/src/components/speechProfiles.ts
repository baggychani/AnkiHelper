import type { NoteType } from '../api'

export type Voice = { name: string; locale: string; display_name: string; gender: string }
export type SpeechProfile = {
  source: number
  target: number
  policy: 'empty' | 'refresh' | 'append'
  label: number | null
  group: 'w' | 'p' | 's'
  prefix: string
  voice: string
  rate: number
}
export type SpeechChoice = SpeechProfile & { gender: 'f' | 'm' | 'x'; display: string }

const key = (item: NoteType) => 'ankihelper:speech:' + item.id
const fieldKey = (item: NoteType, source: number) => key(item) + ':' + item.fields[source]?.name
const normalize = (name: string) => name.toLowerCase().replace(/[\s._-]/g, '')

export function loadProfile(item: NoteType, order?: number): SpeechProfile {
  const fields = item.fields
  const last = localStorage.getItem(key(item))
  const source = order ?? fields.find(f => f.name === last)?.order ?? 0
  const name = normalize(fields[source]?.name ?? '')
  const group = /sentence|example|예문|문장/.test(name) ? 's' : /phrase|idiom|^구$|숙어|관용구/.test(name) ? 'p' : 'w'
  const tags = ['tts', 'sound', 'audio', 'voice', '음성', '발음파일']
  const others = fields.filter(f => f.order !== source)
  const paired = others.find(f => tags.some(tag => [name + tag, tag + name].includes(normalize(f.name))))
  const generic = others.find(f => tags.includes(normalize(f.name)))
  const defaults: SpeechProfile = {
    source, target: (paired ?? generic)?.order ?? -1, policy: 'empty', label: null, group, prefix: '',
    rate: 0, voice: '',
  }
  try {
    const stored = JSON.parse(localStorage.getItem(fieldKey(item, source)) ?? 'null')
    if (!stored) return defaults
    return {
      ...defaults,
      // Remember names instead of column positions so reordering cannot silently redirect audio.
      target: fields.find(f => f.name === stored.target)?.order ?? -1,
      label: fields.find(f => f.name === stored.label)?.order ?? null,
      group: ['w', 'p', 's'].includes(stored.group) ? stored.group : group,
      policy: ['empty', 'refresh', 'append'].includes(stored.policy) ? stored.policy : 'empty',
      rate: Number.isInteger(stored.rate) && Math.abs(stored.rate) <= 50 ? stored.rate : 0,
      voice: typeof stored.voice === 'string' ? stored.voice : defaults.voice,
      prefix: typeof stored.prefix === 'string' ? stored.prefix : '',
    }
  } catch { return defaults }
}

export function rememberProfile(item: NoteType, profile: SpeechProfile) {
  const { source, target, label, policy, voice, rate, group, prefix } = profile
  localStorage.setItem(key(item), item.fields[source].name)
  localStorage.setItem(fieldKey(item, source), JSON.stringify({
    target: item.fields[target]?.name, label: label === null ? null : item.fields[label]?.name,
    policy, voice, rate, group, prefix,
  }))
}

export function chooseVoice(voices: Voice[], profile: SpeechProfile, item: NoteType) {
  const selected = voices.find(v => v.name === profile.voice)
  if (selected) return selected
  const favorite = localStorage.getItem('ankihelper:speech-voice')
  const previous = voices.find(v => v.name === favorite)
  const field = item.fields[profile.source]?.name ?? ''
  const languages = [
    ['hi', 'hindi|힌디어'], ['si', 'sinhala|싱할라'], ['ko', 'korean|한국어'], ['ru', 'russian|러시아어'],
    ['tr', 'turkish|튀르키예어|터키어'], ['en', 'english|영어'], ['ja', 'japanese|일본어'], ['zh', 'chinese|중국어'],
  ]
  for (const hint of [field, item.name]) {
    const lang = languages.find(([, pattern]) => new RegExp(pattern, 'i').test(hint))?.[0]
    const match = lang && voices.find(v => v.locale.startsWith(lang + '-'))
    if (match) return previous?.locale === match.locale ? previous : match
  }
  return previous ?? voices.find(v => v.locale === 'hi-IN') ?? voices[0]
}
