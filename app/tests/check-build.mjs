/**
 * Guards the generated SPA entry point against a half-written or duplicated
 * document, which happens when two `nuxt generate` runs write it at once.
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'

const FILE = path.resolve('.output', 'public', 'index.html')

let html
try {
  html = readFileSync(FILE, 'utf8')
} catch {
  console.error(`build check: ${FILE} is missing; run pnpm generate first`)
  process.exit(1)
}

const problems = []
const trimmed = html.trimEnd()
if (!trimmed.endsWith('</html>')) problems.push('does not end with </html>')
if (html.split('</html>').length - 1 !== 1) problems.push('does not contain exactly one </html>')
if (html.split('</body>').length - 1 !== 1) problems.push('does not contain exactly one </body>')
if ((html.match(/id="__NUXT_DATA__"/g) ?? []).length !== 1) {
  problems.push('does not contain exactly one __NUXT_DATA__ payload')
}
if (trimmed.lastIndexOf('prerenderedAt') > trimmed.lastIndexOf('</html>')) {
  problems.push('has payload data after </html>')
}

if (problems.length > 0) {
  console.error(`build check: ${FILE} is corrupted: ${problems.join('; ')}`)
  process.exit(1)
}
console.log('build check: index.html is intact')
