import { test, expect } from '@playwright/test'

// `__name__` in a built app, on both tracks: a page and its server start no module, so every module has its own name
// and no `if __name__ == "__main__":` block runs.

test('a page: every module has its own name and no main block runs', async ({ page }) => {
  await page.goto('/module-names')
  await expect(page.getByTestId('module-names')).toHaveText('ModuleNames no, names_helper no')
})

test('a server component has its own name and its main block does not run', async ({ page, baseURL }) => {
  test.skip(!baseURL?.endsWith(':3999'), 'the Vite track has no server components')
  const html = await (await page.request.get('/module-names')).text()
  expect(html).toContain('page no')
  expect(html).toContain('ModuleNames no, names_helper no')
})
