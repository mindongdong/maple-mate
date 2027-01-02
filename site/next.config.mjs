import nextra from 'nextra'

// 문서·위키 우선 사이트. 검색(Pagefind)은 MVP 범위 밖 → 비활성(후속 도입).
const withNextra = nextra({
  defaultShowCopyCode: true,
  search: false,
})

// globals.css 의 글꼴 주소와 같은 버전이다
const FONT = 'https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/'

// Next 와 Nextra 가 본문에 스크립트와 스타일을 넣어 'unsafe-inline' 이 필요하다. 개발 서버는 eval 도 쓴다
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${process.env.NODE_ENV === 'development' ? " 'unsafe-eval'" : ''}`,
  `style-src 'self' 'unsafe-inline' ${FONT}`,
  `font-src 'self' ${FONT}`,
  "img-src 'self' data:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ')

const SECURITY_HEADERS = [
  { key: 'Content-Security-Policy', value: CSP },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
]

// 공유 링크의 페이지(#368). 유저가 정한 별명이 나오므로 스크립트는 사이트의 파일만 돌린다
const SHARE_CSP = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'unsafe-inline'",
  "img-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join('; ')

// 주소를 아는 사람만 여는 쪽이라 검색에서 빼고, 다른 사이트로 옮길 때 주소를 넘기지 않는다
const SHARE_HEADERS = [
  { key: 'Referrer-Policy', value: 'no-referrer' },
  { key: 'X-Robots-Tag', value: 'noindex' },
]

export default withNextra({
  reactStrictMode: true,
  poweredByHeader: false,
  // 이름이 같은 머리글은 뒤의 것이 이긴다
  headers: async () => [
    { source: '/:path*', headers: SECURITY_HEADERS },
    { source: '/s/:path*', headers: SHARE_HEADERS },
    // `/s` 는 Next 의 404 라 사이트의 CSP 를 그대로 쓴다
    { source: '/s/:code', headers: [{ key: 'Content-Security-Policy', value: SHARE_CSP }] },
  ],
  // KO 전용: i18n 미설정 (website-docs-plan 미니결정)
  // 옛 봇 메시지의 버튼이 여는 주소. 지우지 않는다
  redirects: async () => [
    { source: '/tutorial', destination: '/getting-started', permanent: true },
  ],
})
