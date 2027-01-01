/** 그림 한 장. 틀 없이 그대로 두고 아래에 설명 한 줄, 누르면 원본이 열린다. */
import type { ReactNode } from 'react'
import { SHOTS } from '@/lib/shots'

export function Shot({
  name,
  children,
}: {
  name: keyof typeof SHOTS
  children: ReactNode
}) {
  const { file, ...image } = SHOTS[name]
  return (
    <figure className="mm-shot">
      <a href={`/shots/${file}`}>
        <img src={`/shots/${file}`} loading="lazy" {...image} />
      </a>
      <figcaption>{children}</figcaption>
    </figure>
  )
}
