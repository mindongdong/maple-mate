/** 첫 화면: 무엇인지 → 하는 일 셋 → 시작하는 순서. 시안은 docs/mockups/site/index.html. */
import type { ReactNode } from 'react'
import { SHOTS } from '@/lib/shots'
import { INVITE_URL, SITE_TAGLINE, USER_INSTALL_URL } from '@/lib/site'
import { Actions, Button } from './Buttons'
import { Name } from './Name'
import { Shot } from './Shot'

function Hero() {
  const { file, alt, ...size } = SHOTS.compare
  return (
    <section className="mm-hero">
      <div className="mm-wrap mm-row">
        <div className="mm-words">
          <h1>{SITE_TAGLINE}</h1>
          <p>
            친구들의 메이플 소식을 채널에 먼저 알려 드려요. 궁금할 때는{' '}
            <Name>/비교</Name> 하나로 한 번에 비교해요.
          </p>
          <Actions>
            <Button href={INVITE_URL} main>서버에 초대하기</Button>
            <Button href="/getting-started">사용법 보기</Button>
          </Actions>
        </div>
        <figure className="mm-shot">
          <img className="mm-peek" src="/mascot.png" alt="" width={512} height={512} />
          <a href={`/shots/${file}`}>
            <picture>
              <source media="(prefers-reduced-motion: reduce)" srcSet={`/shots/${file}`} />
              <img src="/shots/compare.webp" alt={alt} {...size} />
            </picture>
          </a>
          <figcaption>
            <Name>/비교</Name>를 부르면 1·2·3위가 시상대에 서요
          </figcaption>
        </figure>
      </div>
    </section>
  )
}

function Does({ title, shot, children }: { title: ReactNode; shot: ReactNode; children: ReactNode }) {
  return (
    <section className="mm-row">
      <div className="mm-words">
        <h2>{title}</h2>
        {children}
      </div>
      {shot}
    </section>
  )
}

const STEPS: [string, ReactNode][] = [
  ['서버에 초대해요', '메이트가 환영 메시지를 올려요.'],
  [
    'API 키를 등록해요',
    <>
      환영 메시지의 <Name>시작하기</Name>를 눌러요. 캐릭터는 메이트가 알아서 불러와요.
    </>,
  ],
  ['참여에 동의해요', '이제 친구들과 비교하고 소식에 나와요.'],
]

export function Landing() {
  return (
    <div className="mm-landing">
      <Hero />
      <div className="mm-wrap mm-does">
        <Does
          title="먼저 알려 주는 소식"
          shot={<Shot name="news">순위가 바뀐 순간에 올라오는 소식</Shot>}
        >
          <p>역전, 추격, 20성 이상 강화 성공, 레전드리 같은 일이 생기면 바로 카드로 올려요.</p>
          <p>레벨업과 새 기록은 하루 한 번 모아서 알려 드려요. 소식이 없는 날은 조용해요.</p>
        </Does>
        <Does
          title={<>명령은 <Name>/비교</Name>와 <Name>/일정</Name></>}
          shot={<Shot name="item">친구가 낀 장비도 나란히 볼 수 있어요</Shot>}
        >
          <p>
            <Name>/비교</Name>를 부르면 전투력, 레벨, 강화 운, 아이템을 버튼으로 바꿔 봐요. 참여에
            동의한 친구끼리만 비교해요.
          </p>
          <p>
            <Name>/일정</Name>으로 보스 약속과 길드 일정을 잡으면 친구들이 버튼을 눌러 들어와요.
          </p>
        </Does>
        <Does
          title="혼자 쓸 때는 스케줄러"
          shot={<Shot name="scheduler">캐릭터마다 오늘 남은 것이 몇 개인지 보여요</Shot>}
        >
          <p>
            봇 DM에서 <Name>/스케줄러</Name>를 부르면 모든 캐릭터의 남은 일일·주간·보스를 한
            장으로 보여 줘요.
          </p>
          <p>서버가 없어도 쓸 수 있어요.</p>
          <Actions>
            <Button href={USER_INSTALL_URL}>내 계정에 추가</Button>
          </Actions>
        </Does>
      </div>
      <section className="mm-begin">
        <div className="mm-wrap">
          <h2>키 한 번이면 끝나요</h2>
          <ol>
            {STEPS.map(([title, body], i) => (
              <li key={title}>
                <span className="mm-num" aria-hidden>{i + 1}</span>
                <h3>{title}</h3>
                <p>{body}</p>
              </li>
            ))}
          </ol>
          <Actions>
            <Button href="/getting-started">사용법 보기</Button>
            <Button href="/commands">명령과 버튼</Button>
          </Actions>
        </div>
      </section>
    </div>
  )
}
