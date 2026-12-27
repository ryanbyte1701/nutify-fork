/**
 * Main.
 *
 * Frontend module used by Nutify React UI flows and state management.
 */

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from './app/App'
import { initializeTranslations } from './i18n/translate'
import { initializeLegacyNotify } from './lib/legacyNotify'
import { initializeAppearance } from './lib/theme/appearance'
import { registerServiceWorker } from './lib/webapp/pushSubscription'
import '@fortawesome/fontawesome-free/css/all.min.css'
import './styles.css'
import './design-system/appearance-controller.css'
import './design-system/foundation.css'
import './design-system/shell.css'
import './design-system/components.css'
import './design-system/feature-surfaces.css'
import './design-system/theme-accents.css'
import './design-system/responsive.css'
import './design-system/settings-layout.css'
// Material 3 skin loads last so its [data-ui-skin="material"] rules win ties.
import './design-system/skin-material.css'
// Shared form fixes (dropdown overflow, placeholders, unit fields) win over every skin.
import './design-system/form-fixes.css'

initializeLegacyNotify()
initializeAppearance()
registerServiceWorker()

void initializeTranslations().then(() => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
