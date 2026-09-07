import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('@cloudscape-design/components')) {
            const componentName = id.split('@cloudscape-design/components/')[1]?.split('/')[0]
            if (componentName && ['app-layout', 'side-navigation', 'split-panel', 'top-navigation'].includes(componentName)) {
              return 'cloudscape-layout'
            }
            if (
              componentName &&
              [
                'alert',
                'badge',
                'spinner',
                'status-indicator',
              ].includes(componentName)
            ) {
              return 'cloudscape-feedback'
            }
            if (
              componentName &&
              [
                'table',
                'tabs',
              ].includes(componentName)
            ) {
              return 'cloudscape-table'
            }
            if (
              componentName &&
              [
                'area-chart',
                'box',
                'expandable-section',
                'header',
                'link',
                'skeleton',
                'space-between',
              ].includes(componentName)
            ) {
              return 'cloudscape-data'
            }
            if (
              componentName &&
              [
                'button',
                'checkbox',
                'column-layout',
                'container',
                'form',
                'form-field',
                'input',
                'modal',
                'textarea',
              ].includes(componentName)
            ) {
              return 'cloudscape-forms'
            }
            return 'cloudscape-data'
          }
          if (id.includes('@cloudscape-design')) return 'cloudscape-core'
          if (id.includes('react-router-dom') || id.includes('react-router')) return 'react-router'
          if (id.includes('react-dom')) return 'react-dom'
          if (id.includes('react')) return 'react'
          return 'vendor'
        },
      },
    },
  },
})
