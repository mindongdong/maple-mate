/** 공유 링크의 페이지와 그림 (#368, ADR-0038). 자바스크립트 없이 모두 보이는 HTML 한 장이다.
 *  React 페이지로는 503 을 줄 수 없고, 404 의 화면도 자바스크립트가 있어야 그려진다.
 *  보내는 사람의 화면은 `#send` 로 열었을 때 public/share.js 가 <template> 에서 꺼낸다. */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { StoreError, readInfo, readPicture } from './share-store.mjs'

const CODE = /^[A-Za-z0-9_-]{22}$/
const PICTURES = ['card.png', 'preview.png']

// ── HTML ──

class Html {
  constructor(text) {
    this.text = text
  }
}

const ENTITIES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

/** 끼워 넣는 값은 모두 글자로만 나온다. 다른 html`` 만 그대로 들어간다. */
function html(parts, ...values) {
  const safe = values.map((value) =>
    value instanceof Html ? value.text : String(value).replace(/[&<>"']/g, (c) => ENTITIES[c]),
  )
  return new Html(String.raw({ raw: parts }, ...safe))
}

const NONE = html``

/** 어두운 화면은 기기의 설정을 따른다. 사이트의 `.dark` 는 자바스크립트가 붙이는 것이라 여기서 바꿔 적는다. */
function style() {
  const tokens = readFileSync(join(process.cwd(), 'app/tokens.css'), 'utf8')
  const parts = readFileSync(join(process.cwd(), 'app/parts.css'), 'utf8')
  const share = readFileSync(join(process.cwd(), 'app/share.css'), 'utf8')
  const plain = [tokens, parts, share].join('\n').replace(/\/\*[\s\S]*?\*\//g, '')
  const dark = '@media (prefers-color-scheme: dark) { :root {$1} }'
  return new Html(plain.replace(/\.dark \{([^}]*)\}/, dark).replace(/\s+/g, ' '))
}

const STYLE = style()

const document = ({ title, head = NONE, name = 'mm-share', main, after = NONE }) => html`<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
<title>${title}</title>
${head}
<link rel="icon" href="/favicon.png">
<style>${STYLE}</style>
</head>
<body>
<main class="${name}">
${main}
</main>
${after}
</body>
</html>
`

// ── 화면 ──

const korean = (time, options) =>
  new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', ...options }).format(new Date(time))
const DAY = { month: 'long', day: 'numeric' }
const MINUTE = { ...DAY, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }

const ABOUT = html`<a class="mm-btn mm-btn--main" href="/">메이트 알아보기</a>`

function opened(code, info, { site, invite }) {
  const path = `/s/${code}`
  const url = new URL(path, site).href
  return document({
    title: info.title,
    head: html`<meta name="description" content="${info.description}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="메이트">
<meta property="og:locale" content="ko_KR">
<meta property="og:title" content="${info.title}">
<meta property="og:description" content="${info.description}">
<meta property="og:url" content="${url}">
<meta property="og:image" content="${url}/preview.png">
<meta property="og:image:width" content="800">
<meta property="og:image:height" content="400">
<meta name="twitter:card" content="summary_large_image">
<script src="/share.js" defer></script>`,
    main: html`<p class="mm-share-mate"><img src="/logo.png" width="30" height="30" alt="">메이트</p>
<h1>${info.title}</h1>
<img class="mm-share-card" src="${path}/card.png" alt="${info.alt}">
<p class="mm-share-note">${korean(info.as_of, MINUTE)} 기준 · Data based on NEXON Open API</p>
<div class="mm-share-about">
<img src="/mascot/hello.png" width="64" height="64" alt="">
<p>메이트는 디스코드 서버의 친구들끼리 메이플 캐릭터를 비교하는 봇이에요.</p>
</div>
<div class="mm-actions">
${ABOUT}
<a class="mm-btn" href="${invite}">우리 서버에 초대하기</a>
</div>
<p class="mm-share-note">${korean(info.expires_at, DAY)}에 사라져요</p>`,
    after: html`<template>
<h1>받은 사람에게는 이렇게 보여요</h1>
<div class="mm-share-talk">
<img src="${path}/preview.png" alt="" width="800" height="400">
<p>${info.title}</p>
<p>${info.description}</p>
</div>
<div class="mm-actions">
<button class="mm-btn mm-btn--main" type="button">보내기</button>
<button class="mm-btn" type="button">주소 복사</button>
</div>
<p role="status"></p>
</template>`,
  })
}

const ENDED = document({
  title: '이 링크는 끝났어요',
  name: 'mm-missing',
  main: html`<img src="/mascot/sleep.png" width="128" height="128" alt="">
<h1>이 링크는 끝났어요</h1>
<p>30일이 지났거나 그 전에 닫혔어요. 다시 보려면 보낸 사람에게 새 링크를 부탁해 주세요</p>
${ABOUT}`,
})

const DOWN = document({
  title: '지금은 열 수 없어요',
  name: 'mm-missing',
  main: html`<img src="/mascot/stuck.png" width="128" height="128" alt="">
<h1>지금은 열 수 없어요</h1>
<p>잠시 뒤에 다시 열어 주세요</p>`,
})

// ── 응답 ──

/** 지우면 바로 닫히게 어디에도 남기지 않는다. 나머지 머리글은 next.config.mjs 의 SHARE_HEADERS. */
const answer = (status, body, type) =>
  new Response(body, { status, headers: { 'Content-Type': type, 'Cache-Control': 'no-store' } })

/** [응답 코드, 읽은 것]. 형식이 다른 코드는 저장소를 읽지 않는다. */
async function open(code, work) {
  if (!CODE.test(code)) return [404]
  try {
    const found = await work()
    return found ? [200, found] : [404]
  } catch (error) {
    // 다른 오류의 글에는 저장소의 주소가 있을 수 있어 이름만 남긴다
    console.error('공유 링크를 읽지 못함:', error instanceof StoreError ? error.message : error.name)
    return [503]
  }
}

/** links = {site: 사이트의 주소, invite: 초대 링크} */
export async function showPage(code, links) {
  const [status, info] = await open(code, () => readInfo(code))
  const page = { 200: () => opened(code, info, links), 404: () => ENDED, 503: () => DOWN }[status]()
  return answer(status, page.text, 'text/html; charset=utf-8')
}

export async function showPicture(code, file) {
  const [status, image] = PICTURES.includes(file) ? await open(code, () => readPicture(code, file)) : [404]
  return answer(status, image, 'image/png')
}
