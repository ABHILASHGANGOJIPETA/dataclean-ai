import { hostedHeaders } from './hosted-headers'

const backend = process.env.DATACLEAN_RENDER_ORIGIN
if (!backend || !/^https:\/\/[a-z0-9-]+\.onrender\.com$/.test(backend)) {
  throw new Error('Set DATACLEAN_RENDER_ORIGIN to the exact HTTPS Render service origin.')
}

export const config = {
  framework: 'vite',
  buildCommand: 'VITE_DATACLEAN_HOSTED=1 npm run build',
  outputDirectory: 'dist',
  rewrites: [{ source: '/api/:path*', destination: backend + '/api/:path*' }],
  headers: [{
    source: '/:path*',
    headers: Object.entries(hostedHeaders).map(([key, value]) => ({ key, value })),
  }],
}
