import { expect, test } from '@playwright/test'

const click = (page, name) => page.getByRole('button', { name, exact: true }).click()
async function pending(page, quick = false) {
  await page.goto('/')
  await page.getByLabel('Сообщение').fill('Нужен сайт на 15 товаров за 5000 рублей к марту 2027')
  await click(page, 'Отправить обращение')
  const number = await page.locator('h2').innerText()
  await click(page, 'Войти как оператор')
  await click(page, 'Разобрать ' + number)
  await click(page, 'Запустить граф')
  await click(page, 'Подготовить черновик')
  await click(page, quick ? 'Демо · согласование на 1 минуту' : 'Передать на согласование')
  await expect(page.getByText('Ждёт согласования')).toBeVisible()
  await expect(page.getByText(quick ? /Решение до/ : /Демосеанс закончится/)).toBeVisible()
  await click(page, 'Войти как Лидия')
  await expect(page.getByText('Получатель · CRM, Продажи')).toBeVisible()
  await expect(page.getByText('Отправитель · Анна')).toBeVisible()
  await expect(page.getByText('Сумма · 5000.00')).toBeVisible()
  return number
}

test('Истечение минутного согласования в демо', async ({page}) => {
  test.setTimeout(100000)
  await page.setViewportSize({width:375,height:900})
  const number = await pending(page, true)
  await expect(async () => {
    await page.reload()
    await expect(page.getByText('Срок согласования истёк')).toBeVisible({timeout:500})
  }).toPass({intervals:[58000,1500], timeout:80000})
  await expect(page.getByRole('button',{name:'Согласовать',exact:true})).toHaveCount(0)
  await expect(page.getByText(/Номер в CRM/)).toHaveCount(0)
  await click(page,'Вернуться к Ирине')
  await page.getByRole('link',{name:'Открыть обращение ' + number}).click()
  await click(page,'Начать новую ревизию')
  await expect(page.getByText(/Разбор № 2/)).toBeVisible()
})

for (const width of [1440,375,320]) {
  test('Согласование и результат CRM, ' + width, async ({page}) => {
    await page.setViewportSize({width,height:900})
    await pending(page)
    await page.reload()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    const stale = await page.context().newPage()
    await stale.goto('/review')
    await click(page,'Согласовать')
    await expect(page.getByText('Согласовано',{exact:true})).toBeVisible()
    await click(stale,'Согласовать')
    await expect(stale.getByText('Решение не сохранено')).toBeVisible()
    await expect(async () => {
      await page.reload()
      await expect(page.getByText('Записано в CRM')).toBeVisible({timeout:500})
    }).toPass({timeout:15000})
    await expect(page.getByText(/Номер в CRM · L-/)).toHaveCount(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('Возврат с причиной и новая ревизия', async ({page}) => {
  const number = await pending(page)
  await page.getByLabel(/Комментарий/).fill('Проверьте срок')
  await click(page,'Вернуть на доработку')
  await expect(page.getByText('Возвращено на доработку')).toBeVisible()
  await click(page,'Вернуться к Ирине')
  await page.getByRole('link',{name:'Открыть обращение ' + number}).click()
  await expect(page.getByText(/Комментарий · Проверьте срок/)).toBeVisible()
  await click(page,'Начать новую ревизию')
  await expect(page.getByText(/Разбор № 2/)).toBeVisible()
  await click(page,'Запустить граф')
  await click(page,'Подготовить черновик')
  await click(page,'Передать на согласование')
  await click(page,'Войти как Лидия')
  await expect(page.getByText(/Ревизия 2 · Создать лид/)).toBeVisible()
  await click(page,'Отклонить')
  await expect(page.getByText('Отклонено')).toBeVisible()
  await expect(page.getByText(/Номер в CRM/)).toHaveCount(0)
})
