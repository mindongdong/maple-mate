/** 글 속의 이름. 치는 명령은 청록 칩, 누르는 버튼은 회색 칩. MDX 의 `이름` 도 이것으로 그린다. */
import type { ReactNode } from 'react'

export function Name({ children }: { children?: ReactNode }) {
  const command = typeof children === 'string' && children.startsWith('/')
  return <code className={command ? 'mm-name mm-name--cmd' : 'mm-name'}>{children}</code>
}

/** 문장 안의 `이름` 을 칩으로 바꾼다 (commands.json 용). */
export function withNames(text: string): ReactNode[] {
  return text
    .split('`')
    .map((part, i) => (i % 2 ? <Name key={i}>{part}</Name> : part))
}
