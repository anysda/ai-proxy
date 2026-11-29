import { z } from 'zod'

export type Provider = 'anthropic' | 'openai'

const accountStatusSchema = z.enum(['Connected', 'Needs sign-in', 'Error'])
export type AccountStatus = z.infer<typeof accountStatusSchema>

const accountSchema = z.object({
  email: z.string().nullable(),
  plan: z.string().nullable(),
  status: accountStatusSchema,
  status_message: z.string().nullable()
})
export type Account = z.infer<typeof accountSchema>

const tokenSchema = z.object({
  id: z.number(),
  label: z.string(),
  prefix: z.string(),
  created_at: z.string(),
  rotated_at: z.string().nullable()
})
export type TokenRecord = z.infer<typeof tokenSchema>

export const tokenSecretSchema = z.object({
  id: z.number(),
  prefix: z.string(),
  token: z.string(),
  endpoint: z.string()
})
export type TokenSecret = z.infer<typeof tokenSecretSchema>

const usageWindowSchema = z.object({
  remaining_percent: z.number().min(0).max(100).nullable(),
  resets_at: z.iso.datetime().nullable()
})
const usageSchema = z.object({
  short: usageWindowSchema,
  weekly: usageWindowSchema,
  observed_at: z.iso.datetime().nullable()
})
export type ProviderUsage = z.infer<typeof usageSchema>

export const providersResponseSchema = z.object({
  usage: usageSchema,
  account: accountSchema.nullable(),
  tokens: z.array(tokenSchema),
  endpoint: z.string().optional()
})
export const apiErrorSchema = z.object({
  error: z.string(),
  message: z.string()
})

export const sessionSchema = z.object({ authenticated: z.boolean() })

export const authMethodsSchema = z.object({
  password: z.boolean(),
  oidc: z.boolean(),
  oidc_label: z.string()
})
export type AuthMethods = z.infer<typeof authMethodsSchema>

export const oauthStartSchema = z.object({
  generation: z.number().int().positive(),
  url: z.string(),
  state: z.string()
})

export const oauthStatusSchema = z.object({
  status: z.enum(['pending', 'done', 'error']),
  message: z.string().optional()
})

export const browserStateSchema = z.object({
  state: z.enum(['starting', 'running', 'stopped', 'error']),
  stream_url: z.string(),
  generation: z.number().int().nonnegative()
})
export type BrowserState = z.infer<typeof browserStateSchema>

const browserTabSchema = z.object({
  id: z.string(),
  title: z.string(),
  url: z.string()
})

export const browserTabsSchema = z.object({
  active: z.string().nullable(),
  tabs: z.array(browserTabSchema)
})
export type BrowserTabs = z.infer<typeof browserTabsSchema>

export const okSchema = z.object({ ok: z.boolean() })

export const loginRequestSchema = z.object({
  password: z.string().min(1, 'Enter the password')
})

export const newPasswordSchema = z
  .string()
  .min(12, 'Use at least 12 characters')
  .regex(/[A-Z]/, 'Add an uppercase letter')
  .regex(/[a-z]/, 'Add a lowercase letter')
  .regex(/[0-9]/, 'Add a digit')

export const passwordChangeRequestSchema = z.object({
  current_password: z.string().min(1, 'Enter the current password'),
  new_password: newPasswordSchema
})

export const TOKEN_LABEL_NOTE = '1-40 characters: letters, digits, space, - _ .'

export const tokenLabelSchema = z
  .string()
  .min(1, 'Enter a label')
  .max(40, 'Use at most 40 characters')
  .regex(/^[A-Za-z0-9 ._-]+$/, 'Use letters, digits, space, - _ .')
  .refine((label) => label.trim() === label, 'No leading or trailing spaces')

export const TOKEN_LIMIT = 10

const vpnKeySchema = z.object({
  id: z.number(),
  label: z.string(),
  created_at: z.string(),
  rotated_at: z.string().nullable()
})
export type VpnKey = z.infer<typeof vpnKeySchema>

export const vpnStateSchema = z.object({
  // "<IP>:443" of the Reality inbound; the QR link carries the same host.
  endpoint: z.string(),
  keys: z.array(vpnKeySchema)
})

export const vpnKeyConfigSchema = z.object({
  key: vpnKeySchema,
  // The QR payload is the vless:// link; no file configuration is downloaded.
  config: z.string().startsWith('vless://')
})
export type VpnKeyConfig = z.infer<typeof vpnKeyConfigSchema>

export const VPN_LIMIT = 10


/** Creation is blocked once the key limit is reached. */
export function vpnAtLimit(count: number): boolean {
  return count >= VPN_LIMIT
}
