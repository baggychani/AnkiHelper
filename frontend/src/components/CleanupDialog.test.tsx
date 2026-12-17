// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { api, request, type NoteType, type Workspace } from '../api'
import { CleanupDialog } from './CleanupDialog'

vi.mock('../api', () => ({ api: { applyBulk: vi.fn() }, request: vi.fn() }))

const noteType: NoteType = {
  id: '42', name: '어휘', css: '', templates: [],
  fields: ['단어', '뜻', '예문'].map((name, order) => ({ name, order })),
  notes: [['घर', '집', ''], ['दिन', '날', ''], ['घर', '가옥', 'यह घर है।']],
}
const scan = {
  revision: 'r1', groups: [{ rows: [0, 2], reviews: [21, 1] }],
  issues: [{ row: 0, empty: [2], blank: 0, no_cards: false }],
}
const preview = {
  token: 'plan', updated: 1, total: 1, unchanged: 0, skipped: 0, added: 0, card_delta: 0, blank_delta: 0,
  changes: [{ row: 1, status: 'update', fields: [{ name: '예문', before: '', after: 'यह घर है।' }] }],
}

function setup() {
  const onChange = vi.fn()
  const user = userEvent.setup()
  render(<CleanupDialog noteType={noteType} rows={[0, 2]} onCancel={vi.fn()} onChange={onChange} />)
  return { user, onChange }
}

afterEach(() => { cleanup(); vi.resetAllMocks() })

it('shows the selected scope, checks empty fields and keeps donors by default', async () => {
  const { user, onChange } = setup()
  vi.mocked(request).mockResolvedValueOnce(scan).mockResolvedValueOnce(preview)
  vi.mocked(api.applyBulk).mockResolvedValueOnce({ note_types: [noteType] } as Workspace)
  await user.click(screen.getByText('검사하기'))
  expect(request).toHaveBeenCalledWith('/api/note-types/42/cleanup/inspect', expect.objectContaining({
    body: JSON.stringify({ keys: [0], trim: false, ignore_case: false, rows: [0, 2], required: [0, 1, 2] }),
  }))
  await user.click(await screen.findByText('빈 필드·카드 1행'))
  expect(screen.getByText('빈 필드 · 예문')).toBeTruthy()
  await user.click(screen.getByText('중복 후보 1묶음'))
  await user.click(screen.getByLabelText('예문 · 3행 사용'))
  await user.click(screen.getByText('합치기 미리보기'))
  expect(JSON.parse(vi.mocked(request).mock.calls[1][1]!.body as string))
    .toMatchObject({ rows: [0, 2], revision: 'r1', keep: 0, sources: [0, 0, 2], remove: [] })
  await user.click(await screen.findByText('1개 반영'))
  expect(api.applyBulk).toHaveBeenCalledWith('42', 'plan')
  expect(onChange).toHaveBeenCalledExactlyOnceWith({ note_types: [noteType] })
})

it('requires a separate confirmation before deleting any source, including after cancellation', async () => {
  const { user, onChange } = setup()
  vi.mocked(request).mockResolvedValueOnce(scan).mockResolvedValueOnce({ ...preview, removal: {
    token: 'approved', notes: 1, cards: 2, reviewed_cards: 1, templates: [], reviews: 21, backup: true,
  } }).mockResolvedValueOnce({ recovery_path: 'backup.apkg' })
  await user.click(screen.getByText('검사하기'))
  await user.click(await screen.findByLabelText('3행을 기준으로'))
  await user.click(screen.getByLabelText('뜻 · 1행 사용'))
  await user.click(screen.getByLabelText('1행 삭제'))
  await user.click(screen.getByText('합치기 미리보기'))
  await user.click(await screen.findByText('합치기·삭제 확인'))
  expect(screen.getByText('삭제할 복습 기록 21건')).toBeTruthy()
  await user.click(screen.getByText('취소'))
  expect(request).toHaveBeenCalledTimes(2)
  await user.click(screen.getByText('합치기·삭제 확인'))
  await user.click(screen.getByText('노트 삭제'))
  expect(request).toHaveBeenLastCalledWith('/api/note-types/42/cleanup/merge-delete', {
    method: 'POST', body: JSON.stringify({ token: 'plan', confirmation_token: 'approved' }),
  })
  expect(api.applyBulk).not.toHaveBeenCalled()
  expect(onChange).toHaveBeenCalledExactlyOnceWith({ recovery_path: 'backup.apkg' })
})

it('previews regex cleanup on checked columns alone and retains options when going back', async () => {
  const { user } = setup()
  vi.mocked(request).mockResolvedValueOnce(preview)
  await user.click(screen.getByText('일괄 정리'))
  await user.selectOptions(screen.getByLabelText('작업'), 'regex')
  const options = within(screen.getByRole('group', { name: '정리할 필드' }))
  await user.click(options.getByLabelText('단어'))
  await user.click(options.getByLabelText('뜻'))
  fireEvent.change(screen.getByLabelText('정규식'), { target: { value: '^① +' } })
  await user.click(screen.getByText('변경 미리보기'))
  expect(JSON.parse(vi.mocked(request).mock.calls[0][1]!.body as string))
    .toMatchObject({ rows: [0, 2], fields: [1], mode: 'regex', pattern: '^① +', replacement: '' })
  await user.click(await screen.findByText('이전 단계'))
  expect(screen.getByDisplayValue('^① +')).toBeTruthy()
  expect(api.applyBulk).not.toHaveBeenCalled()
})
