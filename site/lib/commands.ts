import data from '@/data/commands.json'

export interface Command {
  name: string
  visibility: 'public' | 'private'
  summary: string
  buttons?: { name: string; summary: string; when?: string }[]
  tip?: string
}
export interface Moved {
  commands: string[]
  menus?: string[]
  now: string
}

export const GROUPS = data.groups as { id: string; commands: Command[] }[]
export const MENUS = data.menus
export const MOVED = data.moved as Moved[]
