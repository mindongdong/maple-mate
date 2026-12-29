// 머리의 메뉴 = 세 쪽. 왼쪽 목록은 없고, 문서에는 오른쪽 목차만 있다.
const plain = { layout: 'full', sidebar: false, breadcrumb: false, pagination: false, timestamp: false }

export default {
  '*': { theme: { ...plain, toc: true } },
  index: { display: 'hidden', theme: { ...plain, toc: false } },
  'getting-started': { title: '시작하기', type: 'page' },
  commands: { title: '명령과 버튼', type: 'page' },
  privacy: { title: '개인정보 처리방침', type: 'page' },
}
