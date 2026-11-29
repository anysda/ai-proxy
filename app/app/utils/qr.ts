import { renderSVG } from 'uqr'

/** Renders the whole text as a scannable SVG QR code. */
export function renderQrSvg(text: string): string {
  return renderSVG(text, { border: 4, ecc: 'M', pixelSize: 8 })
}
