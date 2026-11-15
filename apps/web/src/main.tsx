import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { AppBootstrap } from './app/app-bootstrap'
import { createApp } from './app/create-app'
import { captureFixtureMode } from './services/saved.service'
import { applyDensity, applyTheme, loadPreferences } from './lib/ui-preferences'
import './styles/index.css'

// M2.5: set the theme (and density) on <html> BEFORE React paints, from the
// persisted preference (dark by default), so there is no light flash.
// DEV builds only: `?fixture=populated` selects the populated saved-group fixture.
captureFixtureMode(window.location.search)

const preferences = loadPreferences()
applyTheme(preferences.theme)
applyDensity(preferences.density)

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('#root element not found')
}

const { queryClient, router } = createApp()

createRoot(rootElement).render(
  <StrictMode>
    <AppBootstrap queryClient={queryClient} router={router} />
  </StrictMode>,
)
