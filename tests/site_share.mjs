// 공유 페이지를 Next 없이 부른다 (test_site_share.py). 저장소는 지어낸 것이고 네트워크를 쓰지 않는다.
// 받는 것: {files: {이름: 글}, failure, ask: [[코드, 그림?]]}, 주는 것: {answers, asked, logs, waits}
import { readFileSync } from 'node:fs'
import { showPage, showPicture } from '../site/lib/share-page.mjs'

const { files, failure, ask, links } = JSON.parse(readFileSync(0, 'utf8'))
const asked = []
const waits = []
const logs = []
console.error = (...words) => logs.push(words.join(' '))

const timeout = AbortSignal.timeout
AbortSignal.timeout = (ms) => waits.push(ms) && timeout(failure === 'hang' ? 20 : ms) // 오래 기다리지 않는다

globalThis.fetch = async (url, { headers, ...options }) => {
  asked.push({ url, headers, options: Object.keys(options).sort(), redirect: options.redirect })
  if (failure === 'hang') {
    return new Promise((_, reject) => {
      const stay = setTimeout(() => {}, 60_000)
      options.signal.addEventListener('abort', () => {
        clearTimeout(stay)
        reject(options.signal.reason)
      })
    })
  }
  if (failure === 'down') throw new TypeError(`fetch failed ${url}`)
  if (failure) return new Response(failure.body ?? '', { status: failure.status })
  const body = files[new URL(url).pathname.slice(1)]
  if (body === undefined) return new Response('<Code>NoSuchKey</Code>', { status: 404 })
  return new Response(body)
}

const answers = []
for (const [code, file] of ask) {
  const got = await (file ? showPicture(code, file) : showPage(code, links))
  answers.push({
    status: got.status,
    headers: Object.fromEntries(got.headers),
    body: await got.text(),
  })
}
process.stdout.write(JSON.stringify({ answers, asked, logs, waits }))
