import { expect, test } from '@playwright/test'

const click = (page, name) => page.getByRole('button', { name, exact: true }).click()
async function prepare(page, number) {
  await click(page, 'Разобрать ' + number)
  await click(page, 'Запустить граф')
  await click(page, 'Подготовить черновик')
}

for (const width of [1440, 375, 320]) {
  test('Сверка с CRM и расхождение в одну копейку, ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/')
    await page.getByLabel('Сообщение').fill('Счёт № 48 от 23.02.2026. Поставщик Маяк. Сумма 12 540,71 RUB.')
    await click(page, 'Отправить обращение')
    const number = await page.locator('h2').innerText()
    await click(page, 'Войти как оператор')
    await prepare(page, number)
    await expect(page.getByText('Расхождение при сверке')).toBeVisible()
    await expect(page.getByText('В обращении · 12540.71 RUB')).toBeVisible()
    await expect(page.getByText('CRM I-048 · 12540.70 RUB')).toBeVisible()
    await expect(page.getByRole('alert')).toHaveText('Проверьте поля · сумма')
    await page.reload()
    await expect(page.getByText('Черновик задачи по сверке')).toHaveCount(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await click(page, 'Вернуться к Анне')
    await expect(page.getByText(/CRM I-048/)).toHaveCount(0)
  })
}

test('Черновики по трём отделам не отправляются', async ({ page }) => {
  await page.goto('/')
  await click(page, 'Войти как оператор')
  await prepare(page, 'R-101')
  await expect(page.getByText('Черновик лида')).toBeVisible()
  await expect(page.getByText(/на какой год запланирован запуск/)).toBeVisible()
  await prepare(page, 'R-102')
  await expect(page.getByText('Клиент C-037 · Подписка «Демо Плюс»')).toBeVisible()
  await prepare(page, 'R-103')
  await expect(page.getByText('Возможный повтор счёта')).toBeVisible()
  await expect(page.getByText(/Без отправки и записи в CRM/)).toBeVisible()
})
