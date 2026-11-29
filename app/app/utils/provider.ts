import type { Provider } from './schemas'

export function providerTitle(provider: Provider): string {
  return provider === 'anthropic' ? 'Anthropic' : 'OpenAI'
}

export function providerEndpoint(origin: string, provider: Provider, supplied?: string | null): string {
  if (supplied) return supplied
  const path = provider === 'openai' ? 'openai/v1' : provider
  return `${origin.replace(/\/+$/, '')}/${path}`
}
