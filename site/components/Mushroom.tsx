/** 머리에 두는 메이트 마스코트. 장식이라 대체 글은 비운다. logo.png 는 mascot.png 를 96px 로 줄인 것이다. */
export function MushroomMark({ size }: { size: number }) {
  return <img src="/logo.png" width={size} height={size} alt="" />
}
