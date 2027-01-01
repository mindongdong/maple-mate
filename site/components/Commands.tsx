/** 명령과 버튼 쪽의 목록. 내용은 모두 data/commands.json 에 있다. */
import type { ReactNode } from 'react'
import { GROUPS, MENUS, MOVED, type Command } from '@/lib/commands'
import { Name, withNames } from './Name'

const VISIBILITY = { public: '채널에 올라와요', private: '나만 봐요' }

function Table({
  head,
  rows,
  wide = false,
}: {
  head: [string, string]
  rows: [ReactNode, ReactNode][]
  wide?: boolean
}) {
  return (
    <table className={wide ? 'mm-wide' : undefined}>
      <thead>
        <tr>
          {head.map((title) => (
            <th scope="col" key={title}>{title}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, what], i) => (
          <tr key={i}>
            <td>{name}</td>
            <td>{what}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function CommandCard({ name, visibility, summary, buttons, tip }: Command) {
  return (
    <>
      <p>
        <Name>{`/${name}`}</Name> <small>{VISIBILITY[visibility]}</small>
      </p>
      <p>{withNames(summary)}</p>
      {buttons ? (
        <Table
          head={['버튼', '보여 주는 것']}
          rows={buttons.map((button) => [
            <Name key="name">{button.name}</Name>,
            <>
              {button.summary}
              {button.when ? <small> {button.when}</small> : null}
            </>,
          ])}
        />
      ) : null}
      {tip ? <p className="mm-tip">{withNames(tip)}</p> : null}
    </>
  )
}

export function Commands({ group }: { group: string }) {
  return GROUPS.filter(({ id }) => id === group)
    .flatMap(({ commands }) => commands)
    .map((command) => <CommandCard key={command.name} {...command} />)
}

export function Menus() {
  return (
    <Table
      head={['메뉴', '하는 일']}
      rows={MENUS.map((menu) => [<Name key="name">{menu.name}</Name>, menu.summary])}
    />
  )
}

/** 없어진 이름은 칩으로 그리지 않는다. 누르거나 칠 수 있는 것으로 보이면 안 된다. */
export function Moved() {
  return (
    <Table
      wide
      head={['예전', '지금']}
      rows={MOVED.map(({ commands, menus = [], now }) => [
        [
          ...commands.map((name) => `/${name}`),
          ...menus.map((name) => `우클릭 ${name}`),
        ].join(', '),
        withNames(now),
      ])}
    />
  )
}
