/** Writes text to the system clipboard, falling back to the legacy copy path. */
export async function writeLocalClipboard(text: string): Promise<boolean> {
  if (text === '') return true
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // Some engines allow a clipboard write only through the legacy path.
  }
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let copied: boolean
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  }
  area.remove()
  return copied
}
