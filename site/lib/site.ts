/** 사이트 전역 상수 — 링크는 배포 환경변수로 주입, 없으면 플레이스홀더.
 *  운영자: Vercel 프로젝트 환경변수에 NEXT_PUBLIC_* 를 설정하세요.
 *  (docs/website-deploy-runbook.md 참조) */

export const SITE_URL =
  process.env.NEXT_PUBLIC_SITE_URL ?? 'https://maple-mate.vercel.app'

/** 봇 초대 링크(디스코드 OAuth). 클라이언트 ID 확정 후 env 로 주입.
 *  permissions 는 채널 보기·메시지 보내기·링크 첨부·파일 첨부 (docs/STATE.md). */
export const INVITE_URL =
  process.env.NEXT_PUBLIC_INVITE_URL ??
  'https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&scope=bot%20applications.commands&permissions=52224'

/** 내 계정에 추가하는 링크. 봇을 서버에 넣지 않으므로 권한을 요청하지 않는다. */
export const USER_INSTALL_URL =
  `https://discord.com/oauth2/authorize?client_id=${new URL(INVITE_URL).searchParams.get('client_id')}&integration_type=1&scope=applications.commands`

export const GITHUB_URL = 'https://github.com/mindongdong/maple-mate'

/** Nextra 의 `<Head>`에 넘기는 바탕색. tokens.css 의 `--bg-base`와 같다. */
export const PAGE_BG = { light: '#FFFFFF', dark: '#0F172A' }

export const SITE_NAME = '메이트'
export const SITE_TAGLINE = '서버 친구들이 같이 쓰는 메이플 비서'
export const SITE_DESCRIPTION =
  '친구들의 메이플 소식을 채널에 먼저 알려 드려요. 궁금할 때는 /비교 하나로 한 번에 비교해요. ' +
  '혼자 쓸 때는 봇 DM의 스케줄러가 남은 일일·주간·보스를 챙겨요.'
