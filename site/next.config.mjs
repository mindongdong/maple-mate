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

export default withNextra({
  reactStrictMode: true,
  poweredByHeader: false,
  headers: async () => [{ source: '/:path*', headers: SECURITY_HEADERS }],
  // KO 전용: i18n 미설정 (website-docs-plan 미니결정)
  // 옛 봇 메시지의 버튼이 여는 주소. 지우지 않는다
  redirects: async () => [
    { source: '/tutorial', destination: '/getting-started', permanent: true },
  ],
})
