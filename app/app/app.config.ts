const PANEL = 'rounded-[var(--r)]! border border-[color:var(--line)] bg-[linear-gradient(180deg,var(--card-a),var(--card-b))]! shadow-[inset_0_1px_0_rgba(255,255,255,.05),0_24px_48px_-12px_rgba(0,0,0,calc(.5*var(--shk)))]! ring-0'

export default defineAppConfig({
  ui: {
    colors: {
      primary: 'neutral',
      neutral: 'zinc'
    },
    button: {
      slots: {
        base: 'rounded-full'
      }
    },
    input: {
      slots: {
        base: 'rounded-xl'
      }
    },
    modal: {
      slots: {
        header: 'p-[18px] sm:p-5',
        body: 'p-[18px] sm:p-5',
        footer: 'p-[18px] sm:p-5'
      }
    },
    dropdownMenu: {
      slots: {
        content: PANEL,
        group: 'p-2'
      }
    },
    toaster: {
      slots: {
        viewport: 'pointer-events-none'
      }
    }
  }
})
