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
            return componentName ? `cloudscape-${componentName}` : 'cloudscape-components'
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
