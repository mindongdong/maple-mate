import { showPicture } from '@/lib/share-page.mjs'

type Props = { params: Promise<{ code: string; file: string }> }

/** 공유 링크의 card.png 와 preview.png */
export async function GET(_: Request, { params }: Props) {
  const { code, file } = await params
  return showPicture(code, file)
}
