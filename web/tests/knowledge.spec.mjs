import { expect, test } from '@playwright/test'

const click = (page, name) => page.getByRole('button', { name, exact: true }).click()
async function draft(page, text) {
  await page.goto('/')
  await page.getByLabel('Сообщение').fill(text)
  await click(page, 'Отправить обращение')
  const number = await page.locator('h2').innerText()
  await click(page, 'Войти как оператор')
  await click(page, 'Разобрать ' + number)
  await click(page, 'Запустить граф')
  await click(page, 'Подготовить черновик')
}

for (const width of [1440, 375, 320]) {
  test('Источник инструкции и возврат к черновику, ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await draft(page, 'После обновления не работает экспорт Excel версия 3.2')
    const link = page.getByRole('link', {name: 'Открыть источник · Экспорт таблицы · редакция 2'})
    await expect(link).toBeVisible()
    await expect(page.getByText(/Выгрузить/)).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await link.click()
    const source = page.url()
    await page.reload()
    await expect(page.locator('blockquote')).toContainText('Выгрузить')
    await expect(page.getByText('Excel 3.2 · Редакция 2 · Фрагмент 1')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.getByRole('link', {name: 'Вернуться к черновику'}).click()
    await expect(link).toHaveCount(1)
    await click(page, 'Вернуться к Анне')
    expect((await page.goto(source)).status()).toBe(403)
    await expect(page.getByText(/Выгрузить/)).toHaveCount(0)
  })
}

test('Вместо догадки о версии оператор видит вопрос', async ({page}) => {
  await draft(page, 'Ошибка экспорта Excel версия 8.9')
  await expect(page.getByText(/Уточните, пожалуйста, точную версию/)).toBeVisible()
  await expect(page.getByRole('link', {name:/Открыть источник/})).toHaveCount(0)
})
