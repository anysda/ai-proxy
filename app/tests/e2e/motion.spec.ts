import { expect, test, type Locator } from '@playwright/test'
import { resetStub, signIn } from './helpers'

const EASE = 'cubic-bezier(0.23, 1, 0.32, 1)'

interface Transition {
  property: string
  duration: string
}

/** Pairs each computed transition property with its duration. */
async function transitions(target: Locator): Promise<Transition[]> {
  return target.evaluate((element) => {
    const style = getComputedStyle(element)
    const properties = style.transitionProperty.split(',').map((value) => value.trim())
    const durations = style.transitionDuration.split(',').map((value) => value.trim())
    return properties.map((property, index) => ({
      property,
      duration: durations[index] ?? durations[0] ?? ''
    }))
  })
}

function transitionOf(list: Transition[], property: string): Transition {
  const found = list.find((entry) => entry.property === property)
  expect(found, `transition for ${property}`).toBeDefined()
  return found!
}

/** Captures animations produced by a real pointer/keyboard interaction. */
async function motionSnapshot(target: Locator) {
  return target.evaluate((element) => {
    const style = getComputedStyle(element)
    return {
      transform: style.transform,
      motions: element.getAnimations().map((animation) => {
        const timing = animation.effect?.getTiming()
        return {
          name: animation instanceof CSSAnimation ? animation.animationName : '',
          property: animation instanceof CSSTransition ? animation.transitionProperty : '',
          playState: animation.playState,
          duration: timing?.duration,
          easing: timing?.easing,
          frames: animation.effect instanceof KeyframeEffect ? animation.effect.getKeyframes() : []
        }
      })
    }
  })
}

type MotionSnapshot = Awaited<ReturnType<typeof motionSnapshot>>

function runningMotion(snapshot: MotionSnapshot, name: string) {
  const motion = snapshot.motions.find((entry) => entry.name === name)
  expect(motion, `${name} must be running after the interaction`).toMatchObject({
    playState: 'running',
    duration: 200
  })
  expect(motion!.frames[0]?.easing).toBe(EASE)
  expect(motion!.frames.length).toBeGreaterThan(1)
  expect(motion!.frames[0]).not.toEqual(motion!.frames.at(-1))
  return motion!
}

function runningTransform(snapshot: MotionSnapshot, duration = 160) {
  const motion = snapshot.motions.find((entry) => entry.property === 'transform')
  expect(motion, 'the interaction must start a transform transition').toMatchObject({
    playState: 'running',
    duration,
    easing: EASE
  })
  expect(motion!.frames[0]?.transform).not.toBe(motion!.frames.at(-1)?.transform)
  return motion!
}

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('press starts 160 ms pill and account transitions while colors keep their own timing', async ({ page }) => {
  await signIn(page)
  const pill = page.getByRole('button', { name: 'Copy' })
  const list = await transitions(pill)
  expect(transitionOf(list, 'color').duration).toBe('0.2s')
  expect(transitionOf(list, 'background-color').duration).toBe('0.25s')
  expect(transitionOf(list, 'border-color').duration).toBe('0.25s')

  await pill.hover()
  await page.mouse.down()
  expect(runningTransform(await motionSnapshot(pill)).frames.at(-1)?.transform).toBe('scale(0.97)')
  await page.mouse.up()

  const account = page.getByRole('button', { name: 'Account menu @admin' })
  await account.hover()
  await page.mouse.down()
  expect(runningTransform(await motionSnapshot(account)).frames.at(-1)?.transform).toBe('scale(0.96)')
  await page.mouse.up()
  await page.keyboard.press('Escape')
})

test('hover starts real card and pill-icon transform transitions', async ({ page }) => {
  await signIn(page)
  const card = page.locator('.provider-card')
  await card.hover()
  expect(runningTransform(await motionSnapshot(card)).frames.at(-1)?.transform).toBe('translateY(-1px)')

  const create = page.getByRole('button', { name: 'New token' })
  const icon = create.locator('svg, .iconify').first()
  await create.hover()
  const iconMotion = runningTransform(await motionSnapshot(icon))
  expect(iconMotion.frames.at(-1)?.transform).toBe('translate(1px) scale(1.06)')
})

test('desktop pill travels between links and incoming cards rise into view', async ({ page }) => {
  await signIn(page)
  await page.evaluate(() => document.fonts.ready.then(() => undefined))
  const pill = page.locator('.tab-indicator')
  await expect(pill).toHaveCount(1)
  await expect(pill).toBeVisible()
  await expect(pill).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(page.locator('.tabs a.on')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  for (const name of ['OpenAI', 'Browser', 'VPN']) {
    const link = page.getByRole('navigation', { name: 'Sections' }).getByRole('link', { name })
    const start = (await pill.boundingBox())!
    const end = (await link.boundingBox())!
    const [frames] = await Promise.all([
      link.evaluate(target => new Promise<{ x: number, y: number, opacity: number }[]>(resolve => {
        const frames: { x: number, y: number, opacity: number }[] = []
        const path = target.getAttribute('href')
        const sample = () => {
          const pill = document.querySelector('.tab-indicator')!
          const active = document.querySelector('.tabs a[aria-current="page"]')
          const card = document.querySelector('main .card')
          const arrived = active?.getAttribute('href') === path
          const rect = pill.getBoundingClientRect()
          const opacity = arrived && card ? Number(getComputedStyle(card).opacity) : -1
          frames.push({ x: rect.x, y: arrived && card ? card.getBoundingClientRect().y : -1, opacity })
          if (arrived && Math.abs(rect.x - active!.getBoundingClientRect().x) < 1
            && (path?.endsWith('/browser') || opacity === 1)) resolve(frames)
          else requestAnimationFrame(sample)
        }
        target.addEventListener('click', () => requestAnimationFrame(sample), { once: true })
      })),
      link.click()
    ])
    expect(frames.some(({ x }) => x > Math.min(start.x, end.x) + 2 && x < Math.max(start.x, end.x) - 2)).toBe(true)
    const final = (await pill.boundingBox())!
    expect(Math.abs(final.x - end.x)).toBeLessThan(1)
    await expect.poll(async () => Math.abs((await pill.boundingBox())!.width - end.width)).toBeLessThan(1)
    if (name !== 'Browser') {
      expect(frames.some(({ y, opacity }) => opacity > 0 && opacity < 1 && y > frames.at(-1)!.y + 1)).toBe(true)
    }
  }
})

test('dropdown, dialog and toast run matching open and close animations', async ({ page }) => {
  await signIn(page)
  const account = page.getByRole('button', { name: 'Account menu @admin' })
  await account.click()
  const menu = page.getByRole('menu')
  runningMotion(await motionSnapshot(menu), 'scale-in')
  await page.keyboard.press('Escape')
  runningMotion(await motionSnapshot(menu), 'scale-out')
  await expect(menu).toBeHidden()

  await account.click()
  await page.getByRole('menuitem', { name: 'Change password' }).click()
  const dialog = page.getByRole('dialog')
  runningMotion(await motionSnapshot(dialog), 'scale-in')
  await page.keyboard.press('Escape')
  runningMotion(await motionSnapshot(dialog), 'scale-out')
  await expect(dialog).toBeHidden()

  await page.getByRole('button', { name: 'Copy' }).click()
  const toast = page.locator('[data-slot="viewport"] > li').filter({ hasText: 'Copied' })
  runningMotion(await motionSnapshot(toast), 'scale-in')

  const close = toast.getByRole('button', { name: 'Close' })
  await close.hover()
  await page.mouse.down()
  expect(runningTransform(await motionSnapshot(close)).frames.at(-1)?.transform).toBe('scale(0.9)')
  await page.mouse.up()
  runningMotion(await motionSnapshot(toast), 'scale-out')
  await expect(toast).toBeHidden()
})

test('reduced motion keeps fades but removes pointer transforms', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await signIn(page)

  const card = page.locator('.provider-card')
  await card.hover()
  await expect(card).toHaveCSS('transform', 'none')
  const create = page.getByRole('button', { name: 'New token' })
  const icon = create.locator('svg, .iconify').first()
  await create.hover()
  await expect(icon).toHaveCSS('transform', 'none')

  const pill = page.getByRole('button', { name: 'Copy' })
  await pill.hover()
  await page.mouse.down()
  await expect(pill).toHaveCSS('transform', 'none')
  await page.mouse.up()

  const toastClose = page.locator('[data-slot="viewport"] > li').getByRole('button', { name: 'Close' })
  await toastClose.hover()
  await page.mouse.down()
  await expect(toastClose).toHaveCSS('transform', 'none')
  await page.mouse.up()

  const account = page.getByRole('button', { name: 'Account menu @admin' })
  await account.hover()
  await page.mouse.down()
  await expect(account).toHaveCSS('transform', 'none')
  await page.mouse.up()
  const menu = page.getByRole('menu')
  const snapshot = await motionSnapshot(menu)
  expect(snapshot.transform).toBe('none')
  const fade = runningMotion(snapshot, 'scale-in')
  expect(fade.frames[0]?.opacity).toBe('0')
  expect(fade.frames.at(-1)?.opacity).toBe('1')
  await page.keyboard.press('Escape')

  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page).toHaveURL(/\/panel\/openai$/)
  const main = page.locator('main.tab.on')
  await expect(main.getByRole('heading', { name: 'OpenAI', exact: true })).toBeVisible()
  const route = await motionSnapshot(main)
  expect(route.transform).toBe('none')
  expect(route.motions.some((motion) => motion.name === 'tfade' && motion.playState === 'running')).toBe(true)
  const active = await page.getByRole('link', { name: 'OpenAI' }).boundingBox()
  const indicator = page.locator('.tab-indicator')
  expect(Math.abs((await indicator.boundingBox())!.x - active!.x)).toBeLessThan(1)
  expect((await motionSnapshot(indicator)).motions).toHaveLength(0)
  await expect(card).toHaveCSS('translate', 'none')
})
