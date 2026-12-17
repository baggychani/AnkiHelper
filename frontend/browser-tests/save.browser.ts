import { expect, test, type Page } from '@playwright/test'
import type { Workspace } from '../src/api'

const app = 'http://127.0.0.1:1420'
const edited = '수정한 답'

test.use({ serviceWorkers: 'block' })

async function openData(page: Page, failFirst = false) {
  const workspace: Workspace = {
    source: 'test.apkg', source_name: 'test.apkg', selected_note_type_id: 'basic',
    requires_save_as: false, media_count: 0,
    note_types: [{
      id: 'basic', name: 'Basic', css: '',
      fields: [{ name: 'Front', order: 0 }, { name: 'Back', order: 1 }],
      templates: [{ name: 'Card', front: '{{Front}}', back: '{{Back}}' }],
      notes: [['질문', '원래 답']],
    }],
  }
  const calls: string[] = []
  let releasePatch!: () => void
  const pending = new Promise<void>((resolve) => { releasePatch = resolve })

  // Only Vite assets may reach the network. Mock the API before loading App.
  await page.route('**/*', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (!url.pathname.startsWith('/api/')) {
      return url.origin === app ? route.continue() : route.abort()
    }
    switch (request.method() + ' ' + url.pathname) {
      case 'GET /api/workspace':
        return route.fulfill({ json: workspace })
      case 'GET /api/speech/settings':
        return route.fulfill({ json: { configured: false, region: '' } })
      case 'POST /api/note-types/basic/fields/0/reorder': {
        const { new_order } = request.postDataJSON()
        calls.push('MOVE ' + new_order)
        const type = workspace.note_types[0]
        type.fields = type.fields.reverse().map((field, order) => ({ ...field, order }))
        type.notes.forEach(row => row.reverse())
        return route.fulfill({ json: workspace })
      }
      case 'GET /api/note-types/basic/preview':
        return route.fulfill({ json: { html: '', cloze_ordinals: [], cloze_ordinal: 0 } })
      case 'PATCH /api/note-types/basic/notes/0/fields/1': {
        const { value } = request.postDataJSON()
        calls.push('PATCH ' + value)
        await pending
        if (failFirst) {
          failFirst = false
          return route.fulfill({ status: 500, json: { detail: '셀 수정 실패' } })
        }
        workspace.note_types[0].notes[0][1] = value
        return route.fulfill({ json: workspace })
      }
      case 'POST /api/packages/save':
        calls.push('SAVE ' + workspace.note_types[0].notes[0][1])
        return route.fulfill({ json: { workspace, saved_to: workspace.source, backup: null } })
      default:
        throw new Error('Unexpected API request: ' + request.method() + ' ' + url.pathname)
    }
  })

  await page.goto(app)
  await page.getByRole('navigation').getByRole('button', { name: '카드 데이터' }).click()
  return { calls, releasePatch }
}

test('도구 모음은 창 너비와 관계없이 열 필터까지 한 줄에 배치한다', async ({ page }) => {
  await openData(page)
  const bar = page.getByRole('toolbar', { name: '카드 데이터 도구' })
  await expect(bar.getByRole('button', { name: '열 필터' })).toBeVisible()
  for (const width of [800, 1024, 1160, 1190, 1280, 1440, 1536, 2560]) {
    await page.setViewportSize({ width, height: 800 })
    const metrics = await bar.evaluate(el => ({
      rows: new Set([...el.querySelectorAll('button')].map(b => b.getBoundingClientRect().top)).size,
      overflow: el.scrollWidth - el.clientWidth,
    }))
    expect.soft(metrics, String(width)).toEqual({ rows: 1, overflow: 0 })
  }
})

test('데이터 열 사이에만 구분선이 있고 편집 중에도 같은 글꼴을 쓴다', async ({ page }) => {
  await openData(page)
  const table = page.getByRole('table', { name: '카드 데이터' })
  for (const role of ['columnheader', 'cell'] as const) {
    await expect(table.getByRole(role).nth(1)).toHaveCSS('border-right-width', '1px')
    await expect(table.getByRole(role).last()).toHaveCSS('border-right-width', '0px')
  }
  const value = table.getByRole('button', { name: '원래 답' })
  const font = await value.evaluate(el => getComputedStyle(el).fontFamily)
  await value.dblclick()
  await expect(table.getByRole('textbox')).toHaveCSS('font-family', font)
})

test('필드 손잡이를 다음 행으로 끌면 이름과 예시가 함께 한 번 이동한다', async ({ page }) => {
  const { calls } = await openData(page)
  await page.getByRole('navigation').getByRole('button', { name: '필드 관리' }).click()
  const table = page.getByRole('table', { name: '필드 구성' })
  const grips = table.getByTitle('드래그해서 순서 변경')
  await grips.first().dragTo(grips.last())
  await expect(table.getByLabel('1번 필드 이름')).toHaveValue('Back')
  await expect(table.getByRole('row').nth(1)).toContainText('원래 답')
  expect(calls).toEqual(['MOVE 1'])
})

test('Azure 키를 붙여넣어도 입력값에 원문이 남지 않고 복사와 잘라내기가 차단된다', async ({ page }) => {
  await openData(page)
  await page.getByRole('button', { name: 'Azure TTS' }).click()
  const field = page.getByLabel('Azure Speech 키')
  const blocked = await field.evaluate(el => {
    const clipboardData = new DataTransfer()
    clipboardData.setData('text/plain', 'fake-key')
    return ['paste', 'copy', 'cut'].map(type => !el.dispatchEvent(new ClipboardEvent(type, {
      bubbles: true, cancelable: true, clipboardData,
    })))
  })
  expect(blocked).toEqual([true, true, true])
  await expect(field).toHaveValue('••••••••')
})

async function editCell(page: Page, failFirst = false) {
  const { calls, releasePatch } = await openData(page, failFirst)
  const table = page.getByRole('table', { name: '카드 데이터' })
  await table.getByRole('button', { name: '원래 답' }).dblclick()
  const input = table.getByRole('textbox')
  await input.fill(edited)
  await expect(input).toBeFocused()
  const save = page.getByRole('button', { name: /저장.*Ctrl\+S/ })
  await expect(save).toBeEnabled()
  return { calls, releasePatch, input, save, table }
}

for (const trigger of ['Ctrl+S', '저장 버튼'] as const) {
  test(trigger + ' 사용 시 셀 수정을 기다리고 중복 요청 없이 한 번만 저장한다', async ({ page }) => {
    const { calls, releasePatch, input, save, table } = await editCell(page)
    try {
      if (trigger === 'Ctrl+S') await input.press('Control+s')
      else await save.click() // The mouse press blurs the textarea before click.
      await expect.poll(() => calls).toEqual(['PATCH ' + edited])
      await expect(save).toBeDisabled()
      await page.keyboard.press('Control+s')
      expect(calls).toEqual(['PATCH ' + edited])
    } finally {
      releasePatch()
    }
    await expect(save).toContainText('저장됨')
    await expect(table.getByRole('button', { name: edited })).toBeVisible()
    expect(calls).toEqual(['PATCH ' + edited, 'SAVE ' + edited])
  })
}

test('셀 수정 실패 시 파일 저장을 멈추고 재입력 없이 다시 저장할 수 있다', async ({ page }) => {
  const { calls, releasePatch, input, save } = await editCell(page, true)
  releasePatch()
  await input.press('Control+s')
  const error = page.getByRole('dialog', { name: '작업을 완료하지 못했습니다' })
  await expect(error).toContainText('셀 수정 실패')
  expect(calls).toEqual(['PATCH ' + edited])
  await error.getByRole('button', { name: '확인' }).click()
  await expect(input).toHaveValue(edited)
  await save.click()
  await expect(save).toContainText('저장됨')
  expect(calls).toEqual(['PATCH ' + edited, 'PATCH ' + edited, 'SAVE ' + edited])
})
