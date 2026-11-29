export default defineNuxtConfig({
  compatibilityDate: '2026-11-28',
  ssr: false,
  modules: ['@nuxt/ui', '@nuxt/eslint'],
  css: ['~/assets/css/main.css'],
  nitro: {
    prerender: {
      crawlLinks: false,
      routes: []
    }
  },
  colorMode: { preference: 'light', fallback: 'light', classSuffix: '', dataValue: 'theme' },
  icon: {
    clientBundle: {
      scan: true,
      sizeLimitKb: 512
    }
  },
  devtools: { enabled: false },
  app: {
    head: {
      title: 'ai-proxy',
      htmlAttrs: { lang: 'en' },
      link: [{ rel: 'icon', type: 'image/svg+xml', href: '/favicon.svg' }],
      meta: [{ name: 'robots', content: 'noindex, nofollow' }]
    }
  }
})
