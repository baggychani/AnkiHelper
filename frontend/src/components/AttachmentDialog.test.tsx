// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { open } from '@tauri-apps/plugin-dialog'
import { request, type NoteType } from '../api'
import { AttachmentDialog } from './AttachmentDialog'

vi.mock('../api', () => ({ request: vi.fn() }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }))

const item: NoteType = {
  id: 'hi', name: '힌디어', fields: ['단어', '음성', '표기'].map((name, order) => ({ name, order })),
  css: '', templates: [], notes: [['पैसे', '', 'paise']],
}
const preview = {
  token: 'plan', tasks: 1, characters: 4, updated: 1, unused: [],
  entries: [{ status: 'ready', row: 1, text: 'पैसे', name: 'w_hi_m_paise.mp3', reason: '새 음성' }],
}
const restored = { note_types: [item] }
const mock = vi.mocked(request)
function show(kind: 'folder' | 'speech') {
  const change = vi.fn()
  const cancel = vi.fn()
  const user = userEvent.setup()
  render(<AttachmentDialog noteType={item} tool={{ kind, rows: [0], scope: 'selected' }} onChange={change} onCancel={cancel} />)
  return { change, cancel, user }
}
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); localStorage.clear() })

it('필드별 화자·속도·대상·파일명 설정을 복원하고 원문과 기본 예문을 구별한다', async () => {
  const user = userEvent.setup()
  const speechItem = {
    ...item, fields: ['Hindi', 'TTS', 'Sentence', 'SentenceTTS'].map((name, order) => ({ name, order })),
    notes: [['पैसे', '', 'यह मेरा घर है।', ''], ['नमक', '', 'चाय चाहिए।', '']],
  }
  const renderSpeech = () => render(<AttachmentDialog noteType={speechItem} tool={{ kind: 'speech', rows: [0, 1], scope: 'all' }}
    onChange={vi.fn()} onCancel={vi.fn()} />)
  const voices = [
    { name: 'hi-IN-AartiNeural', locale: 'hi-IN', display_name: 'आरती', gender: 'Female' },
    { name: 'hi-IN-MadhurNeural', locale: 'hi-IN', display_name: 'मधुर', gender: 'Male' },
  ]
  const play = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('Audio', class { play = play; pause = vi.fn() })
  mock.mockImplementation(async (path, init) => {
    if (path.endsWith('/settings')) return { configured: true, region: 'centralindia', key_tail: 'abcd' }
    if (path.endsWith('/voices')) return voices
    const body = JSON.parse(String(init?.body))
    if (path.endsWith('/sample')) return { text: speechItem.notes[body.rows[0]][body.source], name: body.prefix + 'example.mp3' }
    if (path === '/api/speech/preview') return { audio: 'AAAA' }
    if (path.endsWith('/preview')) return preview
    throw new Error(path)
  })
  const view = renderSpeech()
  const sample = () => screen.getByLabelText<HTMLInputElement>('미리 들을 문장')
  const select = (name: string) => screen.getByLabelText<HTMLSelectElement>(name)
  await screen.findByText('아르티 · 여성')
  // 저장된 키는 입력칸 대신 끝 4자리 칩으로 보인다.
  expect(screen.getByText('centralindia')).toBeTruthy()
  expect(screen.getByText('•••• abcd')).toBeTruthy()
  expect(screen.queryByLabelText('Azure Speech 키')).toBeNull()
  expect(select('넣을 필드').value).toBe('1')
  expect(screen.getByLabelText('읽기 속도').textContent).toBe('1.0×')
  // 미리 듣기는 언어 예문 하나뿐이다 (카드 내용 전환 없음). 기본 속도에서는 되돌리기가 꺼져 있다.
  expect(sample().value).toContain('नमस्ते')
  expect(screen.queryByRole('button', { name: '카드 내용' })).toBeNull()
  expect(screen.getByRole('button', { name: '기본 속도' }).hasAttribute('disabled')).toBe(true)
  await user.selectOptions(select('읽을 필드'), '2')
  expect(select('넣을 필드').value).toBe('3')
  await user.click(screen.getByRole('button', { name: '파일명 설정' }))
  expect(select('파일명 종류').value).toBe('s')
  await user.selectOptions(select('화자'), voices[1].name)
  await user.selectOptions(select('파일명 종류'), 'p')
  await user.type(screen.getByLabelText('접두사'), 'hi-')
  await user.click(screen.getByRole('button', { name: '빠르게' }))
  expect(screen.getByLabelText('읽기 속도').textContent).toBe('1.1×')
  expect(screen.getByRole('button', { name: '기본 속도' }).hasAttribute('disabled')).toBe(false)
  await screen.findByText('hi-example.mp3')
  await user.clear(sample())
  await user.type(sample(), 'यह मेरा घर है।')
  expect(mock.mock.calls.some(([path]) => path === '/api/speech/preview')).toBe(false)
  await user.click(screen.getByRole('button', { name: '미리 듣기' }))
  expect(play).toHaveBeenCalledOnce()
  const sent = mock.mock.calls.find(([path]) => path === '/api/speech/preview')
  expect(JSON.parse(String(sent?.[1]?.body))).toEqual({ voice: voices[1].name, rate: 10, text: 'यह मेरा घर है।' })
  view.unmount()
  renderSpeech()
  await waitFor(() => expect(screen.getByLabelText('읽기 속도').textContent).toBe('1.1×'))
  expect(select('화자').value).toBe(voices[1].name)
  expect(select('읽을 필드').value).toBe('2')
  expect(select('넣을 필드').value).toBe('3')
  expect(select('파일명 종류').value).toBe('p')
  await user.click(screen.getByRole('button', { name: /요약 보기/ }))
  expect(await screen.findByText('마두르 · 남성 · 1.1×')).toBeTruthy()
  const review = mock.mock.calls.find(([path]) => path.endsWith('/attachments/preview'))
  expect(JSON.parse(String(review?.[1]?.body))).toMatchObject({ source: 2, target: 3, rate: 10, group: 'p', prefix: 'hi-' })
  mock.mockResolvedValueOnce({ cancelled: true })
  await user.click(screen.getByRole('button', { name: '설정으로' }))
  await user.selectOptions(select('읽을 필드'), '0')
  expect(screen.getByLabelText('읽기 속도').textContent).toBe('1.0×')
  expect(select('넣을 필드').value).toBe('1')
  expect(JSON.stringify(localStorage)).not.toContain('यह मेरा घर')
})

it('only transmits a selected batch after review, retries failures, and applies in a separate step', async () => {
  let attempt = 0
  mock.mockImplementation(async (path, options) => {
    switch (path.split('/').pop()) {
      case 'settings': return { configured: options?.method === 'PUT', region: options?.method ? 'centralindia' : '' }
      case 'voices': return [{ name: 'hi-IN-MadhurNeural', locale: 'hi-IN', display_name: 'Madhur', gender: 'Male' }]
      case 'sample': return { text: 'पैसे', name: 'example.mp3' }
      case 'preview': return preview
      case 'step': return attempt++ ? { remaining: 0, failed: 0, done: 1, errors: [] }
        : { remaining: 0, failed: 1, done: 0, errors: ['오류'] }
      case 'retry': return { remaining: 1, failed: 0, done: 0, errors: [] }
      case 'apply': return restored
      default: throw new Error(path)
    }
  })
  const { user, change } = show('speech')
  const keyField = await screen.findByLabelText<HTMLInputElement>('Azure Speech 키')
  await user.click(keyField)
  await user.paste('  fake-secret  ')
  expect(keyField.value).toBe('•'.repeat(11))
  expect(document.body.innerHTML).not.toContain('fake-secret')
  expect(fireEvent.copy(keyField)).toBe(false)
  expect(fireEvent.cut(keyField)).toBe(false)
  expect(fireEvent.contextMenu(keyField)).toBe(false)
  expect(fireEvent.dragStart(keyField)).toBe(false)
  expect(fireEvent.keyDown(keyField, { ctrlKey: true, key: 'c' })).toBe(false)
  expect(fireEvent.keyDown(keyField, { ctrlKey: true, key: 'x' })).toBe(false)
  await user.selectOptions(screen.getByLabelText('지역'), 'centralindia')
  await user.click(screen.getByRole('button', { name: '연결' }))
  await screen.findByText(/마두르/)
  expect(JSON.parse(mock.mock.calls[1][1]!.body as string)).toEqual({ key: 'fake-secret', region: 'centralindia' })
  expect(screen.queryByLabelText('Azure Speech 키')).toBeNull()
  expect(JSON.stringify(localStorage)).not.toContain('fake-secret')
  await user.click(screen.getByRole('button', { name: '파일명 설정' }))
  await user.selectOptions(screen.getByLabelText('파일명에 쓸 표기'), '2')
  await user.click(screen.getByRole('button', { name: /요약 보기/ }))
  await screen.findByText('w_hi_m_paise.mp3')
  const requests = () => mock.mock.calls.filter(([path]) => !path.endsWith('/sample'))
  expect(requests().map(([url]) => url)).toEqual([
    '/api/speech/settings', '/api/speech/settings', '/api/speech/voices', '/api/note-types/hi/attachments/preview',
  ])
  const payload = JSON.parse(requests()[3][1]!.body as string)
  expect(payload).toMatchObject({ source: 0, target: 1, label: 2, group: 'w', gender: 'm', rows: [0], policy: 'empty' })
  expect(payload).not.toHaveProperty('key')
  expect(screen.getByText('4자')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: '음성 1개 만들기' }))
  await user.click(await screen.findByRole('button', { name: '실패 1개 다시 시도' }))
  expect(change).not.toHaveBeenCalled()
  await user.click(await screen.findByRole('button', { name: '노트 1개에 넣기' }))
  expect(change).toHaveBeenCalledWith(restored)
  expect(requests().slice(4).map(([path]) => path.split('/').pop())).toEqual(['step', 'retry', 'step', 'apply'])
})

it('keeps the key masked when typing, replacing a selection, deleting and pasting a different key', async () => {
  mock.mockResolvedValueOnce({ configured: false, region: '' })
    .mockResolvedValueOnce({ configured: true, region: 'centralindia' }).mockResolvedValueOnce([])
  const { user } = show('speech')
  const field = await screen.findByLabelText<HTMLInputElement>('Azure Speech 키')
  await user.type(field, 'secret')
  expect(field.value).toBe('••••••')
  field.setSelectionRange(1, 4)
  await user.keyboard('ab{Backspace}')
  expect(field.value).toBe('••••')
  await user.paste('second')
  await user.paste('final')
  expect(field.value).toBe('•••••')
  await user.selectOptions(screen.getByLabelText('지역'), 'centralindia')
  await user.click(screen.getByRole('button', { name: '연결' }))
  expect(JSON.parse(mock.mock.calls[1][1]!.body as string).key).toBe('final')
})

it('저장된 키는 칩으로 보이고, 연결 끊기는 길게 누르거나 확인창을 거친다', async () => {
  mock.mockImplementation(async (path, init) => {
    if (path === '/api/speech/settings') return init?.method === 'DELETE'
      ? { configured: false, region: '', key_tail: '' } : { configured: true, region: 'koreacentral', key_tail: 'Wx9z' }
    if (path === '/api/speech/voices') return [{ name: 'hi-IN-MadhurNeural', locale: 'hi-IN', display_name: 'Madhur', gender: 'Male' }]
    if (path.endsWith('/sample')) return { text: 'पैसे', name: 'example.mp3' }
    throw new Error(path)
  })
  const { user } = show('speech')
  await screen.findByText('•••• Wx9z')
  expect(screen.queryByText('음성 목록 새로고침')).toBeNull()
  await user.click(screen.getByRole('button', { name: '키 바꾸기' }))
  const field = screen.getByLabelText<HTMLInputElement>('Azure Speech 키')
  expect(field.placeholder).toContain('Wx9z')
  expect(screen.getByRole('button', { name: '연결' }).hasAttribute('disabled')).toBe(true)
  await user.click(screen.getByRole('button', { name: '돌아가기' }))
  expect(screen.queryByLabelText('Azure Speech 키')).toBeNull()
  await user.click(screen.getByRole('button', { name: '키 바꾸기' }))
  // 연결 끊기는 길게 누르는 버튼(마지막 한 올). 짧게 누르면 확인창으로 간다.
  const hold = screen.getByTestId('hold-button')
  expect(hold.getAttribute('label')).toBe('연결 끊기')
  expect(hold.getAttribute('duration')).toBe('4000')
  act(() => {
    hold.dispatchEvent(new CustomEvent('gc-start'))
    hold.dispatchEvent(new CustomEvent('gc-progress', { detail: { progress: 0.01 } }))
    hold.dispatchEvent(new CustomEvent('gc-cancel'))
  })
  expect(mock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
  await screen.findByText('저장된 키를 이 PC에서 지울까요?')
  await user.click(screen.getByRole('button', { name: '취소' }))
  // 반쯤 누르다 놓으면 아무 일도 없다.
  act(() => {
    hold.dispatchEvent(new CustomEvent('gc-start'))
    hold.dispatchEvent(new CustomEvent('gc-progress', { detail: { progress: 0.5 } }))
    hold.dispatchEvent(new CustomEvent('gc-cancel'))
  })
  expect(screen.queryByText('저장된 키를 이 PC에서 지울까요?')).toBeNull()
  // 끝까지 누르면 바로 끊는다.
  act(() => { screen.getByTestId('hold-button').dispatchEvent(new CustomEvent('gc-confirm')) })
  await waitFor(() => expect(mock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true))
  expect((await screen.findByLabelText<HTMLInputElement>('Azure Speech 키')).placeholder).toBe('키 붙여넣기')
})

it('does not open a speech connection for local files and confirms discard of staged media', async () => {
  vi.mocked(open).mockResolvedValueOnce('C:\\audio')
  mock.mockResolvedValueOnce({ ...preview, unused: ['other.wav'] })
    .mockResolvedValueOnce({ remaining: 0, failed: 0, done: 1, errors: [] })
    .mockResolvedValueOnce({ cancelled: true })
  const { user, change, cancel } = show('folder')
  await user.click(screen.getByText('폴더 선택'))
  await user.click(screen.getByText('연결 미리보기'))
  await user.click(await screen.findByText('미연결 파일 1'))
  expect(screen.getByText('other.wav')).toBeTruthy()
  await user.click(screen.getByText('파일 준비'))
  await screen.findByText('단어장에 반영')
  await user.click(screen.getByText('취소'))
  expect(cancel).not.toHaveBeenCalled()
  await user.click(screen.getByText('버리고 닫기'))
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce())
  expect(change).not.toHaveBeenCalled()
  expect(mock.mock.calls.map(([path]) => path.split('/').pop())).toEqual(['preview', 'step', 'cancel'])
})
