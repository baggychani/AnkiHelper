// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { request } from '../api'
import { SpeechProgress } from './SpeechProgress'

vi.mock('../api', () => ({ request: vi.fn() }))

const props = { total: 220, elapsed: 134, running: true, base: '/attachments/', token: 'job', children: '작업 상세' }
const recent = [3, 2, 1, 0].map(n => ({ name: n + '.mp3', text: '원문 ' + n }))
const progress = { done: 145, remaining: 75, failed: 0, errors: [], current: 'नमस्ते', recent }

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  vi.unstubAllGlobals()
})

it('진행률과 실제 처리 시간으로 남은 시간을 표시하고 일시 정지하면 예상을 숨긴다', async () => {
  const user = userEvent.setup()
  const view = render(<SpeechProgress {...props} progress={progress} />)
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('145')
  expect(screen.getByText('66%')).toBeTruthy()
  expect(screen.getByText('경과 2분 14초')).toBeTruthy()
  expect(screen.getByText('약 1분 10초 남음')).toBeTruthy()
  expect(screen.getByText('नमस्ते')).toBeTruthy()
  expect(screen.queryByText(props.children)).toBeNull()
  await user.click(screen.getByText('전체 작업 목록'))
  await screen.findByText(props.children)
  view.rerender(<SpeechProgress {...props} running={false} progress={progress} />)
  expect(screen.getByText('다음 원문')).toBeTruthy()
  expect(screen.queryByText(/약 .* 남음/)).toBeNull()
  expect(request).not.toHaveBeenCalled()
})

it('시작 전에는 시간을 추측하지 않고 실패를 성공으로 집계하지 않는다', async () => {
  const user = userEvent.setup()
  const view = render(<SpeechProgress {...props} elapsed={0} />)
  expect(screen.getByText('0%')).toBeTruthy()
  expect(screen.queryByText(/약 .* 남음/)).toBeNull()
  view.rerender(<SpeechProgress {...props} running={false}
    progress={{ ...progress, done: 219, remaining: 0, failed: 1, errors: ['전송 오류'] }} />)
  expect(screen.getByText('100%')).toBeTruthy()
  expect(screen.getByText('성공 219개')).toBeTruthy()
  expect(screen.getByText('실패 1개')).toBeTruthy()
  expect(screen.queryByText('नमस्ते')).toBeNull()
  await user.click(screen.getByText('실패한 이유 확인'))
  expect(screen.getByText('전송 오류')).toBeTruthy()
})

it('최근 세 건만 표시하고 생성된 음성만 재생하며 이전 요청이 늦게 끝나도 중복 재생하지 않는다', async () => {
  const user = userEvent.setup()
  const play = vi.fn().mockResolvedValue(undefined)
  const pause = vi.fn()
  vi.stubGlobal('Audio', class { play = play; pause = pause })
  let finish!: (value: { audio: string }) => void
  vi.mocked(request).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ audio: 'dGVzdA==' })
  const view = render(<SpeechProgress {...props} progress={progress} />)
  expect(screen.getAllByRole('button')).toHaveLength(3)
  expect(screen.queryByText('원문 0')).toBeNull()
  await user.click(screen.getByRole('button', { name: '원문 3 재생' }))
  await user.click(screen.getByRole('button', { name: '원문 2 재생' }))
  expect(request).toHaveBeenLastCalledWith('/attachments/listen', {
    method: 'POST', body: JSON.stringify({ token: 'job', name: '2.mp3' }),
  })
  finish({ audio: 'b2xk' })
  await Promise.resolve()
  expect(play).toHaveBeenCalledTimes(1)
  view.rerender(<SpeechProgress {...props} progress={{ ...progress, recent: [recent[0]] }} />)
  expect(screen.getByRole('button', { name: '원문 2 재생 중지' })).toBeTruthy()
  view.unmount()
  expect(pause).toHaveBeenCalledTimes(2)
})
