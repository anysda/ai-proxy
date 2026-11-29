declare module '@novnc/novnc/lib/rfb' {
  export default class RFB {
    constructor(target: HTMLElement, url: string)

    background: string
    scaleViewport: boolean
    clipViewport: boolean
    dragViewport: boolean
    resizeSession: boolean
    showDotCursor: boolean
    qualityLevel: number
    compressionLevel: number

    addEventListener(type: 'connect', listener: () => void): void
    addEventListener(type: 'disconnect', listener: (event: CustomEvent<{ clean: boolean }>) => void): void
    addEventListener(type: 'clipboard', listener: (event: CustomEvent<{ text: string }>) => void): void
    clipboardPasteFrom(text: string): void
    sendKey(keysym: number, code: string, down?: boolean): void
    focus(): void
    disconnect(): void
  }
}

declare module '@novnc/novnc/lib/input/keysym' {
  const KeySym: {
    XK_Control_L: number
    XK_v: number
    XK_V: number
  }
  export default KeySym
}
