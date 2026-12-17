import { test, expect } from '@playwright/test'

test.use({ viewport: { width: 1100, height: 700 } })

test.beforeEach(async ({ page }) => {
  await page.goto('http://127.0.0.1:1420/browser-tests/data-harness.html')
  await expect(page.getByRole('textbox', { name: '카드 내용 검색' })).toBeVisible()
})

test('검색창은 표 위에 있고, 좌우 스크롤바는 액자 아래에 있다', async ({ page }) => {
  const search = page.getByRole('textbox', { name: '카드 내용 검색' })
  const searchBox = await search.boundingBox()
  expect(searchBox?.width ?? 0).toBeGreaterThan(120)
  expect(searchBox?.y ?? 999).toBeLessThan(180)

  const table = page.getByRole('table', { name: '카드 데이터' })
  const before = await table.evaluate((element) => {
    const rect = element.getBoundingClientRect()
    return {
      clientWidth: element.clientWidth,
      scrollWidth: element.scrollWidth,
      clientHeight: element.clientHeight,
      scrollHeight: element.scrollHeight,
      bottom: rect.bottom,
      windowHeight: window.innerHeight,
      docScrollHeight: document.documentElement.scrollHeight,
      docClientHeight: document.documentElement.clientHeight,
    }
  })

  expect(before.scrollWidth).toBeGreaterThan(before.clientWidth + 40)
  expect(before.scrollHeight).toBeGreaterThan(before.clientHeight + 40)
  expect(before.bottom).toBeLessThanOrEqual(before.windowHeight + 1)
  expect(before.docScrollHeight).toBeLessThanOrEqual(before.docClientHeight + 1)

  await table.evaluate((element) => { element.scrollTop = element.scrollHeight })
  const after = await table.evaluate((element) => element.getBoundingClientRect().bottom)
  expect(Math.abs(after - before.bottom)).toBeLessThan(2)
  await expect(search).toBeVisible()
})

test('큰 덱의 마지막 노트를 키보드로 편집하고 결과를 검색할 수 있다', async ({ page }) => {
  await page.goto('http://127.0.0.1:1420/browser-tests/data-harness.html?rows=10000')
  const table = page.getByRole('table', { name: '카드 데이터' })
  await expect(table).toHaveAttribute('aria-rowcount', '10001')
  expect(await table.getByRole('row').count()).toBeLessThan(50)
  await table.getByRole('button', { name: /^ID 값 1 / }).focus()
  await page.keyboard.press('Control+End')
  const last = table.getByRole('button', { name: /^SentenceMeaning 값 10000 / })
  await expect(last).toBeFocused()
  await expect(last).toBeInViewport()
  await page.keyboard.press('F2')
  await table.getByRole('textbox').fill('München')
  await page.keyboard.press('Enter')
  await expect(table.getByRole('button', { name: 'München' })).toBeFocused()
  await page.keyboard.press('Control+f')
  const input = page.getByRole('textbox', { name: '카드 내용 검색' })
  await expect(input).toBeFocused()
  await input.fill('munchen')
  await expect(table).toHaveAttribute('aria-rowcount', '2')
  await expect(table.locator('mark')).toHaveText('München')
  await page.getByRole('combobox', { name: '검색 방식' }).selectOption('plain')
  await expect(table).toHaveAttribute('aria-rowcount', '1')
})
