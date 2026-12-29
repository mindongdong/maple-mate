import { useMDXComponents as getThemeComponents } from 'nextra-theme-docs'
import { Name } from '@/components/Name'

const themeComponents = getThemeComponents()

export function useMDXComponents(
  components?: Record<string, React.ComponentType>,
) {
  return {
    ...themeComponents,
    code: Name,
    ...components,
  }
}
