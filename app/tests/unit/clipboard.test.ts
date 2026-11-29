import { afterEach, describe, expect, it, vi } from 'vitest'
import { writeLocalClipboard } from '../../app/utils/clipboard'

afterEach(() => {
  vi.unstubAllGlobals()
})

function stubLegacyCopy(execResult: boolean) {
  const area = { value: '', style: {} as Record<string, string>, select: vi.fn(), remove: vi.fn() }
  const documentStub = {
    createElement: vi.fn(() => area),
    body: { appendChild: vi.fn() },
    execCommand: vi.fn(() => execResult)
  }
  vi.stubGlobal('document', documentStub)
  return { area, documentStub }
}

describe('writeLocalClipboard', () => {
  it('writes through the async clipboard API when allowed', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText } })

    expect(await writeLocalClipboard('hello')).toBe(true)
    expect(writeText).toHaveBeenCalledWith('hello')
  })

  it('falls back to the legacy copy path when the async API refuses', async () => {
    const writeText = vi.fn(async () => {
      throw new DOMException('denied', 'NotAllowedError')
    })
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    const { area, documentStub } = stubLegacyCopy(true)

    expect(await writeLocalClipboard('hello')).toBe(true)
    expect(area.value).toBe('hello')
    expect(area.select).toHaveBeenCalled()
    expect(documentStub.execCommand).toHaveBeenCalledWith('copy')
    expect(area.remove).toHaveBeenCalled()
  })

  it('reports failure when both paths fail', async () => {
    vi.stubGlobal('navigator', {
      clipboard: {
        writeText: vi.fn(async () => {
          throw new DOMException('denied', 'NotAllowedError')
        })
      }
    })
    stubLegacyCopy(false)

    expect(await writeLocalClipboard('hello')).toBe(false)
  })

  it('ignores empty text', async () => {
    const writeText = vi.fn()
    vi.stubGlobal('navigator', { clipboard: { writeText } })

    expect(await writeLocalClipboard('')).toBe(true)
    expect(writeText).not.toHaveBeenCalled()
  })
})
