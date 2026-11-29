import { describe, expect, it } from 'vitest'
import { createRfbServer } from '../stub/rfb-server.mjs'

describe('createRfbServer', () => {
  it('starts a standalone WebSocket endpoint for the local development stack', async () => {
    const server = createRfbServer()
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    try {
      const address = server.address()
      if (address === null || typeof address === 'string') throw new Error('Missing test port')
      const response = await fetch(`http://127.0.0.1:${address.port}/websockify`)
      expect(response.status).toBe(426)
      expect(await response.text()).toBe('WebSocket upgrade required')
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()))
    }
  })
})
