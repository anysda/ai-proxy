import { describe, expect, it } from 'vitest'
import {
  tokenLabelSchema,
  VPN_LIMIT,
  vpnAtLimit,
  vpnKeyConfigSchema,
  vpnStateSchema
} from '../../app/utils/schemas'
import { renderQrSvg } from '../../app/utils/qr'

const CONFIG =
  'vless://7f3d2c1a-0000-4000-8000-abcdefabcdef@203.0.113.10:443' +
  '?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.nvidia.com' +
  '&fp=chrome&pbk=cHVia2V5LXN0dWItZm9yLXBhbmVsLXRlc3RzLW9ubHkAAA&sid=0123456789abcdef&type=tcp#ai-proxy'

const KEY = {
  id: 1,
  label: 'laptop',
  created_at: '2026-11-29T00:00:00Z',
  rotated_at: null
}

function labelError(value: string): string | undefined {
  const result = tokenLabelSchema.safeParse(value)
  return result.success ? undefined : result.error.issues[0]?.message
}

describe('token labels used by the VPN form', () => {
  it('accepts a label up to 40 characters', () => {
    expect(tokenLabelSchema.parse('my phone')).toBe('my phone')
    expect(labelError('a'.repeat(40))).toBeUndefined()
  })

  it('rejects an empty label', () => {
    expect(labelError('')).toBe('Enter a label')
  })

  it('rejects a label longer than 40 characters', () => {
    expect(labelError('a'.repeat(41))).toBe('Use at most 40 characters')
  })

  it('rejects characters the API does not accept', () => {
    expect(labelError('phone/work')).toBe('Use Latin or Cyrillic letters, digits, space, - _ .')
  })

  it('rejects leading and trailing spaces', () => {
    expect(labelError(' phone')).toBe('No leading or trailing spaces')
    expect(labelError('phone ')).toBe('No leading or trailing spaces')
  })
})

describe('vpnAtLimit', () => {
  it('allows creation below the key limit', () => {
    expect(vpnAtLimit(0)).toBe(false)
    expect(vpnAtLimit(VPN_LIMIT - 1)).toBe(false)
  })

  it('blocks creation at the key limit', () => {
    expect(VPN_LIMIT).toBe(10)
    expect(vpnAtLimit(VPN_LIMIT)).toBe(true)
    expect(vpnAtLimit(VPN_LIMIT + 1)).toBe(true)
  })
})

describe('vpnStateSchema', () => {
  it('parses the endpoint and the key list', () => {
    const state = { endpoint: '203.0.113.10:443', keys: [KEY] }
    expect(vpnStateSchema.parse(state)).toEqual(state)
  })

  it('accepts a rotated key and rejects a key without a label', () => {
    const rotated = { ...KEY, rotated_at: '2026-11-29T01:00:00Z' }
    expect(vpnStateSchema.parse({ endpoint: 'e', keys: [rotated] }).keys[0]?.rotated_at).toBe(
      '2026-11-29T01:00:00Z'
    )
    expect(vpnStateSchema.safeParse({ endpoint: 'e', keys: [{ ...KEY, label: undefined }] }).success).toBe(
      false
    )
  })

  it('ignores a UUID so the credential never has to leave the link', () => {
    const state = vpnStateSchema.parse({ endpoint: 'e', keys: [{ ...KEY, uuid: 'secret-uuid' }] })
    expect(state.keys[0]).toEqual(KEY)
  })
})

describe('vpnKeyConfigSchema', () => {
  it('parses a key with its vless link', () => {
    const value = { key: KEY, config: CONFIG }
    expect(vpnKeyConfigSchema.parse(value)).toEqual(value)
  })

  it('rejects a configuration that is not a vless link', () => {
    expect(vpnKeyConfigSchema.safeParse({ key: KEY, config: '' }).success).toBe(false)
    expect(vpnKeyConfigSchema.safeParse({ key: KEY, config: '[Interface]' }).success).toBe(false)
  })
})

describe('renderQrSvg', () => {
  it('renders the whole configuration as an SVG', () => {
    const svg = renderQrSvg(CONFIG)
    expect(svg.startsWith('<svg')).toBe(true)
    expect(svg).toContain('viewBox')
    expect(svg).toContain('<path')
    expect(svg).toContain('</svg>')
  })

  it('encodes the configuration instead of truncating it', () => {
    expect(renderQrSvg(CONFIG)).not.toBe(renderQrSvg(CONFIG.slice(0, 120)))
    expect(renderQrSvg(CONFIG)).not.toBe(renderQrSvg(`${CONFIG} `))
  })
})
