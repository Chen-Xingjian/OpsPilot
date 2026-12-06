import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { ErrorBoundary } from './observability/ErrorBoundary'
import { installBrowserErrorCapture } from './observability/client'
import './styles.css'

const root = document.getElementById('root')
if (!root) throw new Error('The application root is missing.')

installBrowserErrorCapture()

createRoot(root).render(
  <StrictMode>
    <ErrorBoundary><App /></ErrorBoundary>
  </StrictMode>,
)
