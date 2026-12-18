import process from 'node:process'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

function isOrigin(value, protocol) {
  try {
    const url = new URL(value);
    return url.protocol === protocol && /\.[a-z][a-z0-9-]*$/.test(url.hostname) &&
      !/\.(?:local|internal|localhost)$/.test(url.hostname) && url.pathname === '/' &&
      !url.username && !url.password && !url.search && !url.hash && !url.port;
  } catch {
    return false;
  }
}

export default defineConfig(({ command, mode }) => {
  if (command === 'build' && (process.env.VERCEL || !['development', 'test'].includes(mode))) {
    const env = loadEnv(mode, process.cwd());
    if (!isOrigin(env.VITE_API_URL, 'https:') || (env.VITE_WS_URL && !isOrigin(env.VITE_WS_URL, 'wss:'))) {
      throw new Error('Hosted builds require an HTTPS VITE_API_URL and an optional WSS VITE_WS_URL.');
    }
    if (!env.VITE_FIREBASE_API_KEY || !env.VITE_FIREBASE_APP_ID || !env.VITE_FIREBASE_PROJECT_ID ||
        env.VITE_FIREBASE_AUTH_DOMAIN !== `${env.VITE_FIREBASE_PROJECT_ID}.firebaseapp.com`) {
      throw new Error('Set the Firebase Web App configuration from the same staging Firebase project.');
    }
  }
  return {
    plugins: [react(), tailwindcss()],
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              { name: 'firebase', test: /node_modules[\\/]firebase/ },
              { name: 'react-vendor', test: /node_modules[\\/](react|react-dom|react-router-dom)/ },
              { name: 'icons', test: /node_modules[\\/]lucide-react/ },
            ],
          },
        },
      },
    },
  };
})
