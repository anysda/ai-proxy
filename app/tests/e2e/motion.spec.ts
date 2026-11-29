import { expect, test, type Locator, type Page } from '@playwright/test'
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

/** Arm in the document before the input; teleported surfaces need not exist yet. */
async function observeMotion(page: Page, target: Locator | string, name: string) {
  const node = typeof target === 'string' ? target : await target.elementHandle()
  const observation = await page.evaluateHandle(({ node, name }) => {
    const type = name === 'transform' ? 'transitionstart' : 'animationstart'
    const snapshot = (element: Element) => ({
      transform: getComputedStyle(element).transform,
      motions: element.getAnimations().map((animation) => ({
        name: animation instanceof CSSAnimation ? animation.animationName : '',
        property: animation instanceof CSSTransition ? animation.transitionProperty : '',
        playState: animation.playState,
        duration: animation.effect?.getTiming().duration,
        easing: animation.effect?.getTiming().easing,
        frames: animation.effect instanceof KeyframeEffect ? animation.effect.getKeyframes() : []
      }))
    })
    const result = new Promise<ReturnType<typeof snapshot>>((resolve) => {
      const capture = (event: Event) => {
        const element = event.target
        if (!(element instanceof Element) || (typeof node === 'string' ? !element.matches(node) : element !== node)) return
        if ((event instanceof AnimationEvent ? event.animationName : (event as TransitionEvent).propertyName) !== name) return
        document.removeEventListener(type, capture, true)
        resolve(snapshot(element))
      }
      document.addEventListener(type, capture, true)
    })
    // A handle to the container acknowledges registration without awaiting the event.
    return { result }
  }, { node, name })
  return () => observation.evaluate(observer => observer.result)
}

type MotionSnapshot = Awaited<ReturnType<Awaited<ReturnType<typeof observeMotion>>>>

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
  const press = await observeMotion(page, pill, 'transform')
  await page.mouse.down()
  expect(runningTransform(await press()).frames.at(-1)?.transform).toBe('scale(0.97)')
  await page.mouse.up()

  const account = page.getByRole('button', { name: 'Account menu @admin' })
  await account.hover()
  const accountPress = await observeMotion(page, account, 'transform')
  await page.mouse.down()
  expect(runningTransform(await accountPress()).frames.at(-1)?.transform).toBe('scale(0.96)')
  await page.mouse.up()
  await page.keyboard.press('Escape')
})

test('hover starts real card and pill-icon transform transitions', async ({ page }) => {
  await signIn(page)
  const card = page.locator('.provider-card')
  const lift = await observeMotion(page, card, 'transform')
  await card.hover()
  expect(runningTransform(await lift()).frames.at(-1)?.transform).toBe('translateY(-1px)')

  const create = page.getByRole('button', { name: 'New token' })
  const icon = create.locator('svg, .iconify').first()
  const nudge = await observeMotion(page, icon, 'transform')
  await create.hover()
  const iconMotion = runningTransform(await nudge())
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
    // signIn navigates from VPN to Anthropic; visibility alone is not settlement.
    await expect.poll(() => pill.evaluate(element => {
      const rect = element.getBoundingClientRect()
      const active = document.querySelector('.tabs a.on')!.getBoundingClientRect()
      return element.getAnimations().length === 0 && Math.abs(active.x - rect.x) < 1 && Math.abs(active.width - rect.width) < 1
    })).toBe(true)
    const observation = await link.evaluateHandle(target => {
      const path = target.getAttribute('href')
      const indicator = document.querySelector('.tab-indicator')!
      const frames: { x: number, y: number, opacity: number }[] = []
      const result = new Promise<typeof frames>(resolve => {
        function sample() {
          const pill = indicator
          const active = document.querySelector('.tabs a[aria-current="page"]')
          const card = document.querySelector('main .card')
          const rect = pill?.getBoundingClientRect()
          if (rect?.width && active) {
            const arrived = active.getAttribute('href') === path
            const end = active.getBoundingClientRect()
            const opacity = arrived && card ? Number(getComputedStyle(card).opacity) : -1
            frames.push({ x: rect.x, y: arrived && card ? card.getBoundingClientRect().y : -1, opacity })
            if (arrived && !pill!.getAnimations().length && Math.abs(rect.x - end.x) < 1 && Math.abs(rect.width - end.width) < 1
              && (path?.endsWith('/browser') || opacity === 1)) return resolve(frames)
          }
          requestAnimationFrame(sample)
        }
        // Sample the actual CSS transition at a known point, independent of CI frame rate.
        indicator.addEventListener('transitionrun', function midpoint(event) {
          if ((event as TransitionEvent).propertyName !== 'transform') return
          indicator.removeEventListener('transitionrun', midpoint)
          const animation = indicator.getAnimations().find(a => a instanceof CSSTransition && a.transitionProperty === 'transform')
          if (!animation?.effect) return
          animation.currentTime = Number(animation.effect.getTiming().duration) / 2
          frames.push({ x: indicator.getBoundingClientRect().x, y: -1, opacity: -1 })
        })
        target.addEventListener('click', sample, { capture: true, once: true })
      })
      return { result }
    })
    await link.click()
    const frames = await observation.evaluate(observer => observer.result)
    const start = frames[0]!.x
    const end = (await link.boundingBox())!.x
    expect(frames.some(({ x }) => x > Math.min(start, end) + 2 && x < Math.max(start, end) - 2), `${name}: ${frames.map(f => f.x)}`).toBe(true)
    if (name !== 'Browser') {
      expect(frames.some(({ y, opacity }) => opacity > 0 && opacity < 1 && y > frames.at(-1)!.y + 1)).toBe(true)
    }
  }
})

test('dropdown, dialog and toast run matching open and close animations', async ({ page }) => {
  await signIn(page)
  const account = page.getByRole('button', { name: 'Account menu @admin' })
  const menuIn = await observeMotion(page, '[role=menu]', 'scale-in')
  await account.click()
  const menu = page.getByRole('menu')
  runningMotion(await menuIn(), 'scale-in')
  const menuOut = await observeMotion(page, '[role=menu]', 'scale-out')
  await page.keyboard.press('Escape')
  runningMotion(await menuOut(), 'scale-out')
  await expect(menu).toBeHidden()

  await account.click()
  const dialogIn = await observeMotion(page, '[role=dialog]', 'scale-in')
  await page.getByRole('menuitem', { name: 'Change password' }).click()
  const dialog = page.getByRole('dialog')
  runningMotion(await dialogIn(), 'scale-in')
  const dialogOut = await observeMotion(page, '[role=dialog]', 'scale-out')
  await page.keyboard.press('Escape')
  runningMotion(await dialogOut(), 'scale-out')
  await expect(dialog).toBeHidden()

  const toastIn = await observeMotion(page, '[data-slot=viewport] > li', 'scale-in')
  await page.getByRole('button', { name: 'Copy' }).click()
  const toast = page.locator('[data-slot="viewport"] > li').filter({ hasText: 'Copied' })
  runningMotion(await toastIn(), 'scale-in')

  const close = toast.getByRole('button', { name: 'Close' })
  await close.hover()
  const closePress = await observeMotion(page, close, 'transform')
  await page.mouse.down()
  expect(runningTransform(await closePress()).frames.at(-1)?.transform).toBe('scale(0.9)')
  const toastOut = await observeMotion(page, '[data-slot=viewport] > li', 'scale-out')
  await page.mouse.up()
  runningMotion(await toastOut(), 'scale-out')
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
  const menuIn = await observeMotion(page, '[role=menu]', 'scale-in')
  await account.hover()
  await page.mouse.down()
  await expect(account).toHaveCSS('transform', 'none')
  await page.mouse.up()
  const snapshot = await menuIn()
  expect(snapshot.transform).toBe('none')
  const fade = runningMotion(snapshot, 'scale-in')
  expect(fade.frames[0]?.opacity).toBe('0')
  expect(fade.frames.at(-1)?.opacity).toBe('1')
  await page.keyboard.press('Escape')

  const routeIn = await observeMotion(page, 'main.tab.on', 'tfade')
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page).toHaveURL(/\/panel\/openai$/)
  const main = page.locator('main.tab.on')
  await expect(main.getByRole('heading', { name: 'OpenAI', exact: true })).toBeVisible()
  const route = await routeIn()
  expect(route.transform).toBe('none')
  expect(route.motions.some((motion) => motion.name === 'tfade' && motion.playState === 'running')).toBe(true)
  const active = await page.getByRole('link', { name: 'OpenAI' }).boundingBox()
  const indicator = page.locator('.tab-indicator')
  expect(Math.abs((await indicator.boundingBox())!.x - active!.x)).toBeLessThan(1)
  expect(await indicator.evaluate(element => element.getAnimations().length)).toBe(0)
  await expect(card).toHaveCSS('translate', 'none')
})
