import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { viteStaticCopy } from 'vite-plugin-static-copy'

// Cesium's built static assets live in Build/CesiumUnminified
// (the minified Build/Cesium requires a separate build step not run by npm install).
// We copy the four required directories to /cesium/* so Cesium can find them at runtime.
const cesiumSource = 'node_modules/cesium/Build/CesiumUnminified'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    viteStaticCopy({
      targets: [
        { src: `${cesiumSource}/Workers/**`,     dest: 'cesium/Workers' },
        { src: `${cesiumSource}/Assets/**`,      dest: 'cesium/Assets' },
        { src: `${cesiumSource}/Widgets/**`,     dest: 'cesium/Widgets' },
        { src: `${cesiumSource}/ThirdParty/**`,  dest: 'cesium/ThirdParty' },
      ],
    }),
  ],
  define: {
    // Tell Cesium where its static assets live at runtime
    CESIUM_BASE_URL: JSON.stringify('/cesium'),
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  optimizeDeps: {
    // Let Vite pre-bundle Cesium and all its CJS sub-dependencies
    // (mersenne-twister, urijs, etc.) into proper ESM modules.
    // Excluding cesium caused a chain of SyntaxError crashes in the browser.
    include: ['cesium'],
  },
  build: {
    rollupOptions: {
      output: {
        // Split Cesium into its own chunk for better caching
        manualChunks(id) {
          if (id.includes('cesium')) {
            return 'cesium';
          }
        },
      },
    },
  },
})
