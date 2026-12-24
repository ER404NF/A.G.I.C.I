import type { QueryClient } from '@tanstack/react-query'
import { createBrowserRouter, redirect, type RouteObject } from 'react-router'
import { HomePage } from '../pages/home/home-page'
import { LoginPage } from '../pages/login/login-page'
import { firstRunLoader, publicOnlyLoader, protectedLoader, rootLoader } from './auth-loader'
import { ProtectedLayout } from './protected-layout'
import { PublicOnlyLayout } from './public-only-layout'
import { RouteErrorBoundary } from './route-error-boundary'
import { APP_CHILD, ROUTES } from './routes'

// M2.6 / M2.7: React Router Data Mode. The router is created ONCE, outside
// React state, from the single QueryClient (so loaders and components share
// one session cache).
export function appRoutes(queryClient: QueryClient): RouteObject[] {
  return [
    {
      path: ROUTES.root,
      loader: rootLoader(queryClient),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: ROUTES.login,
      loader: publicOnlyLoader(queryClient),
      element: <PublicOnlyLayout />,
      errorElement: <RouteErrorBoundary />,
      children: [{ index: true, element: <LoginPage /> }],
    },
    {
      path: ROUTES.setup,
      element: <PublicOnlyLayout />,
      errorElement: <RouteErrorBoundary />,
      children: [
        {
          index: true,
          loader: firstRunLoader(queryClient),
          lazy: async () => ({
            Component: (await import('../pages/setup/first-run-page')).FirstRunPage,
          }),
        },
      ],
    },
    {
      path: ROUTES.app,
      loader: protectedLoader(queryClient),
      element: <ProtectedLayout />,
      errorElement: <RouteErrorBoundary />,
      children: [
        { index: true, element: <HomePage /> },
        // Route-only modules are lazy-loaded (M2.85); login, the protected
        // layout and Home stay in the initial chunk.
        {
          path: APP_CHILD.news,
          lazy: async () => ({
            Component: (await import('../pages/news/news-page')).NewsPage,
          }),
        },
        {
          path: APP_CHILD.settings,
          lazy: async () => ({
            Component: (await import('../pages/settings/settings-layout')).SettingsLayout,
          }),
          children: [
            {
              index: true,
              lazy: async () => ({
                Component: (await import('../pages/settings/settings-index')).SettingsIndex,
              }),
            },
            {
              path: APP_CHILD.settingsAppearance,
              lazy: async () => ({
                Component: (await import('../pages/settings/appearance-settings'))
                  .AppearanceSettings,
              }),
            },
            {
              path: APP_CHILD.settingsSetup,
              lazy: async () => ({
                Component: (await import('../pages/settings/setup-check')).SetupCheck,
              }),
            },
            {
              path: APP_CHILD.settingsDataSources,
              lazy: async () => ({
                Component: (await import('../pages/settings/data-sources-settings'))
                  .DataSourcesSettings,
              }),
            },
            {
              path: APP_CHILD.settingsAbout,
              lazy: async () => ({
                Component: (await import('../pages/settings/about-page')).AboutPage,
              }),
            },
          ],
        },
        {
          path: APP_CHILD.demo,
          lazy: async () => {
            const { DemoPage } = await import('../pages/demo/demo-page')
            return { Component: () => <DemoPage /> }
          },
        },
        {
          path: APP_CHILD.traders,
          lazy: async () => ({
            Component: (await import('../pages/traders/traders-page')).TradersPage,
          }),
        },
        {
          path: APP_CHILD.exposure,
          lazy: async () => ({
            Component: (await import('../pages/exposure/exposure-page')).ExposurePage,
          }),
        },
        {
          path: APP_CHILD.agent,
          lazy: async () => ({
            Component: (await import('../pages/agent/agent-page')).AgentPage,
          }),
        },
        {
          path: APP_CHILD.watchlists,
          lazy: async () => ({
            Component: (await import('../pages/watchlists/watchlists-page')).WatchlistsPage,
          }),
        },
        {
          path: APP_CHILD.instrument,
          lazy: async () => ({
            Component: (await import('../pages/instrument/instrument-page')).InstrumentPage,
          }),
        },
      ],
    },
    // Development-only diagnostics (auth-guarded like every other private
    // route); excluded from production builds.
    ...(import.meta.env.DEV
      ? [
          {
            path: '/dev',
            loader: protectedLoader(queryClient),
            element: <ProtectedLayout />,
            errorElement: <RouteErrorBoundary />,
            children: [
              {
                path: 'system',
                lazy: async () => ({
                  Component: (await import('../features/dev-diagnostics/SystemDiagnosticsPage'))
                    .SystemDiagnosticsPage,
                }),
              },
            ],
          },
        ]
      : []),
    // Catch-all: anything unknown goes through the auth-aware root redirect.
    { path: '*', loader: () => redirect(ROUTES.root) },
  ]
}

export function createAppRouter(queryClient: QueryClient) {
  return createBrowserRouter(appRoutes(queryClient))
}

export type AppRouter = ReturnType<typeof createAppRouter>
