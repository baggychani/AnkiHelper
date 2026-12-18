import { expect, it } from 'vitest'
import { defaultSample, speedLabel, voiceLabel } from './speechLabels'

const hindi = { name: 'hi-IN-AartiNeural', locale: 'hi-IN', display_name: 'आरती', gender: 'Female' }

it('힌디어·싱할라어의 현지 문자 대신 한글 화자명과 성별을 표시한다', () => {
  expect(voiceLabel(hindi)).toBe('아르티 · 여성')
  expect(voiceLabel({ ...hindi, name: 'hi-IN-MadhurNeural', gender: 'Male' })).toBe('마두르 · 남성')
  expect(voiceLabel({ ...hindi, name: 'si-LK-ThiliniNeural', locale: 'si-LK' })).toBe('틸리니 · 여성')
  expect(voiceLabel({ ...hindi, name: 'ko-KR-OtherNeural', locale: 'ko-KR', display_name: '지수' })).toBe('지수 · 여성')
})

it('다국어·고음질 버전과 새 화자를 짧은 이름으로 구별한다', () => {
  const voices = ['Ava', 'AvaMultilingual', 'Ava:DragonHDLatest', 'Ava:DragonHDV2', 'Future', 'Next']
    .map(id => ({ ...hindi, name: 'en-US-' + id + 'Neural', locale: 'en-US' }))
  const labels = voices.map(v => voiceLabel(v, voices))
  expect(labels.slice(0, 3)).toEqual(['에이바 · 여성', '에이바 (다국어) · 여성', '에이바 (고음질) 1 · 여성'])
  expect(new Set(labels).size).toBe(voices.length)
  expect(labels.join('')).not.toMatch(/[a-zA-Z]/)
})

it('기본 예문은 선택한 언어와 문자 체계에 맞추고 미지원 언어에서도 비어 있지 않다', () => {
  expect(defaultSample('hi-IN')).toMatch(/नमस्ते/)
  expect(defaultSample('si-LK')).toMatch(/ආයුබෝවන්/)
  expect(defaultSample('zh-CN')).toContain('天气')
  expect(defaultSample('zh-TW')).toContain('天氣')
  expect(defaultSample('en-GB')).toMatch(/Hello/)
  expect(defaultSample('und')).toMatch(/1, 2/)
})

it('읽기 속도를 배속으로 보여 준다', () => {
  expect(speedLabel(0)).toBe('1.0×')
  expect(speedLabel(10)).toBe('1.1×')
  expect(speedLabel(-50)).toBe('0.5×')
  expect(speedLabel(25)).toBe('1.25×')
})
