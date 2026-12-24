import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/outfit'
import './styles.css'
import App from './portal'

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
