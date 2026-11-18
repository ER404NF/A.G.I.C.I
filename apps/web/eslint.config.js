import js from '@eslint/js'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import globals from 'globals'
import tseslint from 'typescript-eslint'

// M1.12.3/M1.27: ESLint + @typescript-eslint (not oxlint — deliberately
// swapped from create-vite's current default template to match the
// spec's explicit dependency list).
export default tseslint.config(
  // `coverage/` (istanbul's generated HTML report, M1.26.2) found
  // missing here by actually running `pnpm lint` after `pnpm
  // test:coverage` for the first time — its generated `.js` report
  // assets produced real lint warnings otherwise.
  { ignores: ['dist', 'playwright-report', 'test-results', 'coverage'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2023,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
    },
  },
)
