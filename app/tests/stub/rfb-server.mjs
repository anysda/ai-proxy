import { createHash } from 'node:crypto'
import http from 'node:http'
import { constants, deflateSync, inflateSync } from 'node:zlib'

const WIDTH = 1280
const HEIGHT = 800
const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
const SERVER_INIT = Buffer.concat([
  Buffer.from([0x05, 0x00, 0x03, 0x20]),
  Buffer.from([32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0]),
  Buffer.from([0, 0, 0, 6]),
  Buffer.from('Chrome')
])

function desktopPixels() {
  const pixels = Buffer.alloc(WIDTH * HEIGHT * 4)
  for (let y = 0; y < HEIGHT; y += 1) {
    for (let x = 0; x < WIDTH; x += 1) {
      let color = [248, 249, 250]
      if (y < 40) color = [32, 33, 36]
      else if (y < 82) color = [255, 255, 255]
      if (y > 5 && y < 39 && x > 18 && x < 260) color = [60, 64, 67]
      if (y > 12 && y < 28 && x > 276 && x < 292) color = [95, 99, 104]
      if (y > 48 && y < 72 && x > 82 && x < 1050) color = [241, 243, 244]
      if (y > 140 && y < 156 && x > 90 && x < 520) color = [218, 220, 224]
      if (y > 190 && y < 360 && x > 90 && x < 1190) color = [255, 255, 255]
      const offset = (y * WIDTH + x) * 4
      pixels[offset] = color[2]
      pixels[offset + 1] = color[1]
      pixels[offset + 2] = color[0]
    }
  }
  return pixels
}

const DESKTOP = desktopPixels()
const FRAMEBUFFER_UPDATE = Buffer.concat([
  Buffer.from([0, 0, 0, 1, 0, 0, 0, 0, 0x05, 0x00, 0x03, 0x20, 0, 0, 0, 0]),
  DESKTOP
])
const EMPTY_UPDATE = Buffer.from([0, 0, 0, 0])
const CONNECTIONS = new Set()
const CAPS = 1 << 24, REQUEST = 1 << 25, NOTIFY = 1 << 27, PROVIDE = 1 << 28

function extendedClipboard(actions, payload = Buffer.alloc(0)) {
  const header = Buffer.alloc(12)
  header[0] = 3
  header.writeInt32BE(-4 - payload.length, 4)
  header.writeUInt32BE(actions | 1, 8) // UTF-8 text format
  return Buffer.concat([header, payload])
}

function webSocketFrame(payload, opcode = 0x2) {
  let header
  if (payload.length < 126) {
    header = Buffer.from([0x80 | opcode, payload.length])
  } else if (payload.length <= 0xffff) {
    header = Buffer.alloc(4)
    header[0] = 0x80 | opcode
    header[1] = 126
    header.writeUInt16BE(payload.length, 2)
  } else {
    header = Buffer.alloc(10)
    header[0] = 0x80 | opcode
    header[1] = 127
    header.writeBigUInt64BE(BigInt(payload.length), 2)
  }
  return Buffer.concat([header, payload])
}

function nextWebSocketFrame(buffer) {
  if (buffer.length < 2) return null
  const opcode = buffer[0] & 0x0f
  const masked = (buffer[1] & 0x80) !== 0
  let length = buffer[1] & 0x7f
  let offset = 2
  if (length === 126) {
    if (buffer.length < 4) return null
    length = buffer.readUInt16BE(2)
    offset = 4
  } else if (length === 127) {
    if (buffer.length < 10) return null
    const longLength = buffer.readBigUInt64BE(2)
    if (longLength > BigInt(16 * 1024 * 1024)) throw new Error('WebSocket frame too large')
    length = Number(longLength)
    offset = 10
  }
  const maskLength = masked ? 4 : 0
  if (buffer.length < offset + maskLength + length) return null
  const payload = Buffer.from(buffer.subarray(offset + maskLength, offset + maskLength + length))
  if (masked) {
    const mask = buffer.subarray(offset, offset + 4)
    for (let index = 0; index < payload.length; index += 1) payload[index] ^= mask[index % 4]
  }
  return { opcode, payload, rest: buffer.subarray(offset + maskLength + length) }
}

function clientMessageLength(buffer) {
  if (buffer.length === 0) return 0
  const type = buffer[0]
  if (type === 0) return 20
  if (type === 2) {
    if (buffer.length < 4) return 0
    return 4 + buffer.readUInt16BE(2) * 4
  }
  if (type === 3) return 10
  if (type === 4) return 8
  if (type === 5) return 6
  if (type === 6) {
    if (buffer.length < 8) return 0
    return 8 + Math.abs(buffer.readInt32BE(4))
  }
  return -1
}

function serveRfb(socket, onCutText, onKeyEvent) {
  CONNECTIONS.add(socket)
  socket.on('close', () => CONNECTIONS.delete(socket))
  let networkBuffer = Buffer.alloc(0)
  let protocolBuffer = Buffer.alloc(0)
  let step = 'version'
  let sentDesktop = false
  const send = (payload) => socket.write(webSocketFrame(payload))

  function consumeProtocol(payload) {
    protocolBuffer = Buffer.concat([protocolBuffer, payload])
    if (step === 'version' && protocolBuffer.length >= 12) {
      protocolBuffer = protocolBuffer.subarray(12)
      send(Buffer.from([1, 1]))
      step = 'security'
    }
    if (step === 'security' && protocolBuffer.length >= 1) {
      protocolBuffer = protocolBuffer.subarray(1)
      send(Buffer.from([0, 0, 0, 0]))
      step = 'init'
    }
    if (step === 'init' && protocolBuffer.length >= 1) {
      protocolBuffer = protocolBuffer.subarray(1)
      send(SERVER_INIT)
      step = 'messages'
    }
    if (step !== 'messages') return

    while (protocolBuffer.length > 0) {
      const length = clientMessageLength(protocolBuffer)
      if (length < 0) {
        socket.destroy()
        return
      }
      if (length === 0 || protocolBuffer.length < length) return
      const type = protocolBuffer[0]
      const message = protocolBuffer.subarray(0, length)
      protocolBuffer = protocolBuffer.subarray(length)
      if (type === 2) {
        for (let offset = 4; offset < length; offset += 4) {
          if (message.readUInt32BE(offset) === 0xc0a1e5ce) {
            send(extendedClipboard(CAPS | REQUEST | NOTIFY | PROVIDE, Buffer.alloc(4)))
          }
        }
      }
      if (type === 6 && message.readInt32BE(4) >= 0) onCutText(message.subarray(8).toString('latin1'))
      else if (type === 6) {
        const flags = message.readUInt32BE(8)
        if (flags === (NOTIFY | 1)) send(extendedClipboard(REQUEST))
        if (flags === (PROVIDE | 1)) {
          const body = inflateSync(message.subarray(12), { finishFlush: constants.Z_SYNC_FLUSH, maxOutputLength: 1 << 20 })
          onCutText(body.subarray(4, 3 + body.readUInt32BE()).toString('utf8').replaceAll('\r\n', '\n'))
        }
      }
      if (type === 4) onKeyEvent(message.readUInt32BE(4), message[1] === 1)
      if (type === 3) {
        send(sentDesktop ? EMPTY_UPDATE : FRAMEBUFFER_UPDATE)
        sentDesktop = true
      }
    }
  }

  socket.on('data', (chunk) => {
    networkBuffer = Buffer.concat([networkBuffer, chunk])
    try {
      while (true) {
        const frame = nextWebSocketFrame(networkBuffer)
        if (frame === null) break
        networkBuffer = frame.rest
        if (frame.opcode === 0x8) {
          socket.end(webSocketFrame(Buffer.alloc(0), 0x8))
          return
        }
        if (frame.opcode === 0x9) {
          socket.write(webSocketFrame(frame.payload, 0xa))
          continue
        }
        if (frame.opcode === 0x2 || frame.opcode === 0x1) consumeProtocol(frame.payload)
      }
    } catch {
      socket.destroy()
    }
  })
  socket.on('error', () => socket.destroy())
  send(Buffer.from('RFB 003.008\n'))
}

export function closeRfbConnections() {
  for (const socket of CONNECTIONS) socket.destroy()
}

export function sendRfbClipboard(text) {
  const content = Buffer.from(`${text}\0`, 'utf8')
  const size = Buffer.alloc(4)
  size.writeUInt32BE(content.length)
  const payload = extendedClipboard(PROVIDE, deflateSync(Buffer.concat([size, content])))
  for (const socket of CONNECTIONS) socket.write(webSocketFrame(payload))
}

/** Adds a cookie-authenticated standard RFB endpoint at /websockify. */
export function attachRfbServer(server, authenticate = () => true, onCutText = () => {}, onKeyEvent = () => {}) {
  server.on('upgrade', (request, socket) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1')
    if (url.pathname !== '/websockify') {
      socket.destroy()
      return
    }
    const key = request.headers['sec-websocket-key']
    if (!authenticate(request) || typeof key !== 'string') {
      socket.write('HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n')
      socket.destroy()
      return
    }
    const accept = createHash('sha1').update(key + WS_GUID).digest('base64')
    socket.write(
      'HTTP/1.1 101 Switching Protocols\r\n' +
        'Upgrade: websocket\r\n' +
        'Connection: Upgrade\r\n' +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
    )
    serveRfb(socket, onCutText, onKeyEvent)
  })
}

/** Creates a standalone RFB stub for the local development stack. */
export function createRfbServer(authenticate, onCutText, onKeyEvent) {
  const server = http.createServer((request, response) => {
    response.writeHead(426, { 'content-type': 'text/plain; charset=utf-8' })
    response.end('WebSocket upgrade required')
  })
  attachRfbServer(server, authenticate, onCutText, onKeyEvent)
  return server
}
