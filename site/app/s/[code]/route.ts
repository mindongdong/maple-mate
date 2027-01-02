import { showPage } from '@/lib/share-page.mjs'
import { INVITE_URL, SITE_URL } from '@/lib/site'

type Props = { params: Promise<{ code: string }> }

/** 공유 링크의 페이지. 로그인 없이 주소를 아는 사람만 연다 (ADR-0038). */
export async function GET(_: Request, { params }: Props) {
  return showPage((await params).code, { site: SITE_URL, invite: INVITE_URL })
}
