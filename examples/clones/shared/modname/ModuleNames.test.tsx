// `__name__` in modules a bundler loads: the module's own name, and no `if __name__ == "__main__":` block runs.
import { it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ModuleNames } from './ModuleNames.ps'

it('every module has its own name and no main block runs', () => {
  render(<ModuleNames />)
  expect(screen.getByTestId('module-names')).toHaveTextContent(/^ModuleNames no, names_helper no$/)
})
