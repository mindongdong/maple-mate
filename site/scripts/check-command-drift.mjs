#!/usr/bin/env node
/**
 * commands.json 구조 검증 (사이트측 sanity check).
 * 봇과 견주는 일은 pytest(tests/test_website_command_drift.py)가 한다.
 * 여기서는 JSON 파싱, 필수 필드, 이름 중복, 짝이 안 맞는 칩 표시만 본다.
 */
import { readFileSync } from 'node:fs'

const data = JSON.parse(
  readFileSync(new URL('../data/commands.json', import.meta.url), 'utf8'),
)

const errors = []
const seen = new Set()

function check(name, summary, where) {
  if (!name) errors.push(`${where}: name 누락`)
  if (!summary) errors.push(`${where} ${name}: 설명 누락`)
  if ((summary ?? '').split('`').length % 2 === 0) errors.push(`${where} ${name}: \` 의 짝이 안 맞음`)
}

function once(name, where) {
  if (seen.has(name)) errors.push(`${where}: 이름 중복 ${name}`)
  seen.add(name)
}

const commands = data.groups.flatMap((group) => group.commands)
for (const command of commands) {
  check(command.name, command.summary, '명령')
  once(command.name, '명령')
  if (!['public', 'private'].includes(command.visibility)) {
    errors.push(`명령 ${command.name}: visibility 불명 ${command.visibility}`)
  }
  for (const button of command.buttons ?? []) check(button.name, button.summary, '버튼')
}
for (const menu of data.menus) {
  check(menu.name, menu.summary, '메뉴')
  once(menu.name, '메뉴')
}
for (const row of data.moved) {
  check(row.commands?.[0], row.now, '예전 명령')
  for (const name of [...row.commands, ...(row.menus ?? [])]) once(name, '예전 명령')
}

if (errors.length) {
  console.error('commands.json 검증 실패:')
  for (const e of errors) console.error('  - ' + e)
  process.exit(1)
}
console.log(
  `commands.json OK — 명령 ${commands.length}개, 메뉴 ${data.menus.length}개, 예전 명령 ${data.moved.length}줄`,
)
