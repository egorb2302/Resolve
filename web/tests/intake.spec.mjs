import { expect, test } from '@playwright/test'

const send = page => page.getByRole('button', { name: /Отправить/ })
const open = async page => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Новое обращение' })).toBeVisible()
  await expect(page.getByLabel('Сообщение')).toBeEditable()
}
const file = { name: 'счёт.txt', mimeType: 'text/plain', buffer: Buffer.from('Бюро Север · 12 540,70 RUB') }

test('Ошибка вложений сохраняет черновик и ключ', async ({page}) => {
  await open(page)
  const original = page.url()
  await page.getByLabel('Сообщение').fill('Можно уточнить срок?')
  await page.getByLabel('Вложения').setInputFiles([file, file, file, file])
  await send(page).click()
  await expect(page.getByRole('alert')).toContainText('трёх файлов')
  await expect(page.getByLabel('Сообщение')).toHaveValue('Можно уточнить срок?')
  expect(page.url()).toEqual(original)
  await page.getByLabel('Вложения').setInputFiles(file)
  await send(page).click()
  await expect(page.locator('h1')).toHaveText('Обращение принято')
})

for (const width of [1440, 375, 320]) {
  test('Сообщение с вложением и повторное открытие, ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await open(page)
    await page.getByLabel('Сообщение').fill('Нужен магазин к марту')
    await page.keyboard.press('Tab')
    await expect(page.getByLabel('Вложения')).toBeFocused()
    await expect(page.getByLabel('Вложения')).not.toHaveCSS('outline-style','none')
    await page.getByLabel('Вложения').setInputFiles(file)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await send(page).focus()
    await page.keyboard.press('Enter')
    await expect(page.getByText('Обращение принято', { exact: true })).toBeVisible()
    const number = await page.locator('h2').innerText()
    await page.reload()
    await expect(page.locator('h2')).toHaveText(number)
    await page.getByText('Мои обращения').click()
    await expect(page.getByText(number)).toHaveCount(1)
    await expect(page.locator('li')).toHaveCount(3)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('Пустой ввод, текст без файла и уточнение', async ({page}) => {
  await open(page)
  await send(page).click()
  await expect(page.getByRole('alert')).toContainText('Добавьте сообщение')
  await page.getByLabel('Сообщение').fill('Экспорт не работает')
  await send(page).click()
  await expect(page.locator('h1')).toHaveText('Обращение принято')
  await page.getByText('Мои обращения').click()
  await page.getByRole('listitem').filter({hasText: 'R-101 ·'}).getByRole('link', {name: 'Нужно уточнение'}).click()
  await expect(page.locator('h1')).toHaveText('Ответ на R-101')
  await page.getByLabel('Сообщение').fill('Март 2027 года')
  await send(page).click()
  await expect(page.locator('h1')).toHaveText('Ответ принят')
  await expect(page.locator('h2')).toHaveText('R-101')
})

test('Потерянный ответ после сохранения и восстановление по адресу формы', async ({page}) => {
  await open(page)
  const original = page.url()
  await page.getByLabel('Вложения').setInputFiles(file)
  let committed = false
  await page.route(original, async route => {
    const response = await route.fetch({ maxRedirects: 0 })
    committed = response.status() === 303
    await route.abort()
  }, { times: 1 })
  await send(page).click()
  await expect.poll(() => committed).toBe(true)
  const recovered = await page.context().newPage()
  await recovered.goto(original)
  await expect(recovered.locator('h1')).toHaveText('Обращение принято')
  await recovered.getByText('Мои обращения').click()
  await expect(recovered.locator('li')).toHaveCount(3)
})
