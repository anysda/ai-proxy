import type { InjectionKey, ShallowRef } from 'vue'

// Both views display the same desktop; move its canvas instead of decoding a second stream.
export const signInViewportKey: InjectionKey<ShallowRef<HTMLElement | null>> = Symbol('signInViewport')
