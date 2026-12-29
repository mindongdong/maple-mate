import type { ReactNode } from 'react'

/** 버튼 줄. 모바일에서는 세로로 쌓인다. */
export function Actions({ children }: { children: ReactNode }) {
  return <div className="mm-actions">{children}</div>
}

/** main 은 한 쪽에 하나만 쓴다. */
export function Button({
  href,
  main = false,
  children,
}: {
  href: string
  main?: boolean
  children: ReactNode
}) {
  return (
    <a className={main ? 'mm-btn mm-btn--main' : 'mm-btn'} href={href}>
      {children}
    </a>
  )
}
