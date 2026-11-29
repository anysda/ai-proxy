#!/usr/bin/env node
// Standard RFB stub for the local development stack; never installed on the VPS.
import { createRfbServer } from '../app/tests/stub/rfb-server.mjs'

const port = Number(process.env.PORT ?? 8444)
const server = createRfbServer()
server.listen(port, '127.0.0.1', () => {
  console.log(`RFB stub on ws://127.0.0.1:${port}/websockify`)
})
