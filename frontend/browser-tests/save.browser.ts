import { expect, test, type Page } from '@playwright/test'
import type { Workspace } from '../src/api'

const app = 'http://127.0.0.1:1420'
const edited = '수정한 답'

test.use({ serviceWorkers: 'block' })

async function editCell(page: Page, failFirst = false) {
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
