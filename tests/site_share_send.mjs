// 보내는 화면의 site/public/share.js 를 지어낸 브라우저에서 돌린다 (test_site_share.py).
// 받는 것: {url, share: 없음|ok|AbortError|다른 오류, copies, mouse, click: [버튼 이름]}
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

const { url, share, copies, mouse, click } = JSON.parse(readFileSync(0, 'utf8'))
const source = readFileSync(new URL('../site/public/share.js', import.meta.url), 'utf8')

const element = (text, ...classes) => {
  const list = new Set(classes)
  const one = { textContent: text, gone: false, selected: false }
  one.classList = { add: (name) => list.add(name), remove: (name) => list.delete(name) }
  one.remove = () => (one.gone = true)
  one.main = () => list.has('mm-btn--main')
  return one
}
const buttons = [element('보내기', 'mm-btn', 'mm-btn--main'), element('주소 복사', 'mm-btn')]
const said = element('')
let replaced = false
const main = {
  replaceChildren: () => (replaced = true),
  querySelectorAll: () => buttons,
  querySelector: () => said,
}
const sent = []
const copied = []
const location = new URL(url)
const fail = (name) => Object.assign(new Error(name), { name })
const navigator = {
  ...(share && {
    share: async (data) => {
      sent.push(data)
      if (share !== 'ok') throw fail(share)
    },
  }),
  ...(copies && { clipboard: { writeText: async (text) => void copied.push(text) } }),
}
vm.runInNewContext(source, {
  location,
  navigator,
  history: { replaceState: (_, __, to) => (location.href = new URL(to, location).href) },
  matchMedia: (query) => ({ matches: query === '(pointer: fine)' && mouse }),
  getSelection: () => ({ selectAllChildren: (one) => (one.selected = true) }),
  document: {
    querySelector: (what) => (what === 'main' ? main : { content: { cloneNode: () => ({}) } }),
  },
})
for (const name of click) {
  const button = buttons.find((one) => one.textContent === name && !one.gone)
  await button.onclick()
}
process.stdout.write(
  JSON.stringify({
    address: location.href,
    replaced,
    shown: buttons.filter((one) => !one.gone).map((one) => [one.textContent, one.main()]),
    said: said.textContent,
    selected: said.selected,
    sent,
    copied,
  }),
)
