// The family sign-in page: replaces Gramps Web's <grampsjs-login> without
// forking its frontend. The Dockerfile appends this file to Gramps' config.js,
// which its bundle imports first, so this runs before the bundle registers its
// own elements: we wrap customElements.define and hand over our class when it
// asks for "grampsjs-login". If upstream renames that element, or this file
// throws, the stock login page simply comes back.
//
// Open /login?password for the stock page on purpose: it has the username and
// password boxes, for the accounts that are not a person's e-mail address.
try { (() => {
  if (new URLSearchParams(location.search).has('password')) return

  // ---------------------------------------------------------------- artwork
  // A cyanotype of wheat that forks once per generation,
  // from a single stem. Seeded, so it is the same plant on every visit.
  const rng = seed => () => {
    seed = (seed + 0x6d2b79f5) | 0
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
  const n = v => v.toFixed(1)

  function plant() {
    const r = rng(1850)
    const out = []
    const at = (x, y, a, d) => [x + Math.cos(a) * d, y + Math.sin(a) * d]

    function blade(x, y, a, len, side) {
      const [mx, my] = at(x, y, a + side * 0.35, len * 0.55)
      const [tx, ty] = at(mx, my, a + side * 1.15, len * 0.6)
      const [kx, ky] = at(mx, my, a + side * 0.35 - side * 1.57, 9)
      out.push(`<path d="M${n(x)} ${n(y)}Q${n(mx)} ${n(my)} ${n(tx)} ${n(ty)}Q${n(kx)} ${n(ky)} ${n(x)} ${n(y)}Z" opacity=".72"/>`)
    }

    function ear(x, y, a) {
      const deg = (a * 180) / Math.PI + 90
      for (let i = 0; i < 9; i++) {
        const [px, py] = at(x, y, a, i * 11)
        for (const s of [-1, 1]) {
          const [kx, ky] = at(px, py, a + s * 1.57, 6.2 - i * 0.35)
          out.push(`<ellipse cx="${n(kx)}" cy="${n(ky)}" rx="${n(4.6 - i * 0.16)}" ry="10.5" transform="rotate(${n(deg + s * 24)} ${n(kx)} ${n(ky)})"/>`)
          const [ax, ay] = at(kx, ky, a + s * (0.2 + r() * 0.14), 52 + r() * 34)
          out.push(`<path d="M${n(kx)} ${n(ky)}L${n(ax)} ${n(ay)}" class="awn"/>`)
        }
      }
      const [ex, ey] = at(x, y, a, 100)
      out.push(`<ellipse cx="${n(ex)}" cy="${n(ey)}" rx="3.6" ry="10" transform="rotate(${n(deg)} ${n(ex)} ${n(ey)})"/>`)
    }

    const LEN = [250, 190, 150, 120]
    const FORK = [0.34, 0.25, 0.19]
    function grow(x, y, from, to, gen) {
      const len = LEN[gen] * (0.9 + r() * 0.2)
      const [cx, cy] = at(x, y, from, len * 0.5)
      const [x2, y2] = at(cx, cy, to, len * 0.5)
      out.push(`<path d="M${n(x)} ${n(y)}Q${n(cx)} ${n(cy)} ${n(x2)} ${n(y2)}" class="stem" stroke-width="${n(6.4 - gen * 1.25)}"/>`)
      if (gen < 3) blade(cx, cy, from, 150 - gen * 22, r() > 0.5 ? 1 : -1)
      if (gen === 3) return ear(x2, y2, to)
      for (const s of [-1, 1]) grow(x2, y2, to, to + s * FORK[gen] * (0.8 + r() * 0.4), gen + 1)
    }
    const up = -Math.PI / 2
    grow(300, 1010, up, up + 0.03, 0)
    return out.join('')
  }

  // ------------------------------------------------------------------- page
  const base = window.familySigninAssets || '/signin/'

  const FONTS = `
    @font-face{font-family:"Sorts Mill Goudy";src:url("${base}fonts/SortsMillGoudy-Regular.woff2") format("woff2");font-display:swap}
    @font-face{font-family:"Atkinson Hyperlegible";src:url("${base}fonts/AtkinsonHyperlegible-Regular.woff2") format("woff2");font-display:swap}
    @font-face{font-family:"Atkinson Hyperlegible";font-weight:700;src:url("${base}fonts/AtkinsonHyperlegible-Bold.woff2") format("woff2");font-display:swap}`

  const CSS = `
    :host{--prussian:#0e3560;--deep:#0a2848;--paper:#fbfcfd;--ink:#13263c;--soft:#4a5d73;--line:#8fa3b8;--wheat:#f0b429;--wrong:#a3261b;
      position:fixed;inset:0;z-index:1000;overflow:auto;background:var(--paper);color:var(--ink);color-scheme:light;
      font:400 1.1875rem/1.5 "Atkinson Hyperlegible",Verdana,sans-serif}
    *{box-sizing:border-box}
    [hidden]{display:none!important}
    .page{min-height:100%;display:grid;grid-template-columns:minmax(0,44vw) minmax(0,1fr)}
    .print{position:relative;overflow:hidden;background:var(--prussian)}
    .print svg{position:absolute;inset:0;width:100%;height:100%;display:block}
    .wheat{fill:#eef5fc;animation:expose 1.8s ease-out both}
    .wheat .stem{fill:none;stroke:#eef5fc;stroke-linecap:round}
    .wheat .awn{fill:none;stroke:#eef5fc;stroke-width:.9;opacity:.7}
    @keyframes expose{from{opacity:.06}to{opacity:1}}
    @media (prefers-reduced-motion:reduce){.wheat{animation:none}}
    main{display:flex;flex-direction:column;justify-content:center;padding:3rem clamp(2rem,6vw,6.5rem)}
    .sheet{width:100%;max-width:27rem}
    h1{font:400 clamp(2.5rem,4.4vw,3.6rem)/1.05 "Sorts Mill Goudy",Georgia,serif;color:var(--deep);margin:0 0 .9rem;letter-spacing:-.01em}
    h1:focus{outline:none}
    p{margin:0}
    .lede{color:var(--soft);margin-bottom:2.2rem;max-width:24rem}
    .story{font:400 1.45rem/1.35 "Sorts Mill Goudy",Georgia,serif;color:var(--ink)}
    .lede strong{color:var(--ink);overflow-wrap:anywhere}
    label{display:block;font-weight:700;margin-bottom:.45rem}
    input{width:100%;min-height:3.6rem;padding:.6rem 1rem;font:inherit;font-size:1.25rem;color:var(--ink);background:#fff;border:2px solid var(--line);border-radius:6px}
    input.code{font-family:Arial,Helvetica,sans-serif;font-size:1.9rem;letter-spacing:.32em;font-weight:700}
    input[aria-invalid=true]{border-color:var(--wrong)}
    button{font:inherit;cursor:pointer}
    .go{width:100%;min-height:3.7rem;margin-top:1rem;border:0;border-radius:6px;background:var(--prussian);color:#fff;font-size:1.25rem;font-weight:700}
    .go:hover{background:var(--deep)}
    .go[disabled]{opacity:.65;cursor:progress}
    :is(input,button,a):focus-visible{outline:4px solid var(--wheat);outline-offset:2px}
    .hint{margin-top:.9rem;color:var(--soft)}
    .wrong{margin-top:.6rem;color:var(--wrong);font-weight:700}
    .wrong:empty{display:none}
    .notice{margin-bottom:1.6rem;padding:.8rem 1rem;border-left:6px solid var(--wheat);background:#fdf4dd}
    .other{margin-top:2.4rem}
    .other p{color:var(--soft);margin-bottom:.6rem}
    .pair{display:grid;grid-template-columns:1fr 1fr;gap:.75rem}
    .alt{display:flex;align-items:center;justify-content:center;gap:.6rem;min-height:3.2rem;background:#fff;color:var(--ink);border:2px solid #cfd9e3;border-radius:6px;text-decoration:none}
    .alt:hover{border-color:var(--line)}
    .alt svg{width:1.25rem;height:1.25rem;flex:none}
    .links{margin-top:1.4rem;display:flex;flex-wrap:wrap;gap:.4rem 1.8rem}
    .link{background:none;border:0;padding:.5rem 0;color:var(--prussian);text-decoration:underline;text-underline-offset:.2em}
    .help{margin-top:2.4rem;color:var(--soft)}
    .help a{color:var(--prussian)}
    @media (max-width:52rem){
      .page{grid-template-columns:1fr;grid-template-rows:auto 1fr}
      .print{height:clamp(8.5rem,22vh,13rem)}
      main{justify-content:flex-start;padding:1.5rem 1.5rem 2.5rem}
      .sheet{margin:0 auto}
      .lede{margin-bottom:1.4rem}
      .other,.help{margin-top:1.7rem}
      .tall{display:none!important}
    }
    @media (min-width:52.01rem){.wide{display:none!important}}`

  const GOOGLE = '<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.5 0 6.7 1.2 9.2 3.6l6.9-6.9C35.9 2.4 30.5 0 24 0 14.6 0 6.5 5.4 2.6 13.2l8 6.2C12.4 13.7 17.7 9.5 24 9.5z"/><path fill="#4285F4" d="M47 24.6c0-1.6-.2-3.1-.4-4.6H24v9h12.9c-.6 3-2.3 5.5-4.8 7.2l7.7 6C44.4 38 47 31.8 47 24.6z"/><path fill="#FBBC05" d="M10.5 28.6a14.5 14.5 0 0 1 0-9.2l-8-6.2a24 24 0 0 0 0 21.6l8-6.2z"/><path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.7-6c-2.2 1.5-4.9 2.3-8.2 2.3-6.3 0-11.6-4.2-13.5-9.9l-8 6.2C6.5 42.6 14.6 48 24 48z"/></svg>'
  const MICROSOFT = '<svg viewBox="0 0 22 22" aria-hidden="true"><path fill="#F25022" d="M0 0h10.5v10.5H0z"/><path fill="#7FBA00" d="M11.5 0H22v10.5H11.5z"/><path fill="#00A4EF" d="M0 11.5h10.5V22H0z"/><path fill="#FFB900" d="M11.5 11.5H22V22H11.5z"/></svg>'

  const ART = `<defs><filter id="soft" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="5"/></filter></defs>
    <g class="wheat" transform="translate(300 1010) scale(.87) translate(-290 -1010)"><g filter="url(#soft)" opacity=".35">${plant()}</g><g>${plant()}</g></g>`

  const HTML = `
    <div class="page">
      <div class="print" aria-hidden="true">
        <svg class="tall" viewBox="0 0 600 1000" preserveAspectRatio="xMidYMax slice">${ART}</svg>
        <svg class="wide" viewBox="20 165 560 270" preserveAspectRatio="xMidYMid slice">${ART}</svg>
      </div>
      <main><div class="sheet">
        <form class="ask" novalidate>
          <p class="notice" role="status" hidden>That account isn’t on the family list yet. Try the email address you gave Chris.</p>
          <h1>Our Family Tree</h1>
          <p class="lede story">All of our branches, going back more than 400 years.</p>
          <label for="email">Your email address</label>
          <input id="email" type="email" name="email" autocomplete="email" inputmode="email" autocapitalize="off" spellcheck="false" aria-describedby="ask-hint ask-wrong">
          <p class="wrong" id="ask-wrong" role="alert"></p>
          <button class="go">Email me a code</button>
          <p class="hint" id="ask-hint">You don’t need a password. We’ll send you a 6-digit code.</p>
          <div class="other">
            <p>Or sign in with</p>
            <div class="pair">
              <a class="alt" rel="external" href="/api/signin/with/google">${GOOGLE}Google</a>
              <a class="alt" rel="external" href="/api/signin/with/microsoft">${MICROSOFT}Microsoft</a>
            </div>
          </div>
        </form>
        <form class="answer" novalidate hidden>
          <h1 tabindex="-1">Check your email</h1>
          <p class="lede">We sent a code to <strong class="to"></strong>. If it isn’t there in a minute, look in your junk folder, and check that’s the address you gave Chris.</p>
          <label for="code">6-digit code</label>
          <input id="code" class="code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" aria-describedby="answer-wrong">
          <p class="wrong" id="answer-wrong" role="alert"></p>
          <button class="go">Sign in</button>
          <div class="links">
            <button type="button" class="link again">Send another code</button>
            <button type="button" class="link back">Use a different email</button>
          </div>
        </form>
        <p class="help">Trouble signing in? <a href="mailto:support@chrismiller.xyz">Ask Chris for help</a>.</p>
      </div></main>
    </div>`

  // Where someone has got to, kept for as long as a code lasts. The page does not
  // stay put while they fetch it: Gramps reloads once on a first visit, when its
  // service worker takes over, and a phone may drop the tab behind the mail app.
  const KEPT = 'family-signin'
  const keep = state => {
    try { localStorage.setItem(KEPT, JSON.stringify({...state, at: Date.now()})) } catch { /* private mode */ }
  }
  const kept = () => {
    try {
      const state = JSON.parse(localStorage.getItem(KEPT))
      return Date.now() - state.at < 600000 ? state : {}
    } catch { return {} }
  }
  const forget = () => {
    try { localStorage.removeItem(KEPT) } catch { /* private mode */ }
  }

  class FamilySignin extends HTMLElement {
    connectedCallback() {
      if (this.shadowRoot) return
      if (!document.getElementById('family-signin-fonts')) {
        const s = Object.assign(document.createElement('style'), {id: 'family-signin-fonts', textContent: FONTS})
        document.head.append(s)
      }
      document.title = 'Our Family Tree'
      const root = this.attachShadow({mode: 'open'})
      root.innerHTML = `<style>${CSS}</style>${HTML}`
      this.$ = q => root.querySelector(q)
      this.$('.ask').addEventListener('submit', e => this._ask(e))
      this.$('.answer').addEventListener('submit', e => this._answer(e))
      this.$('.again').addEventListener('click', () => this._again())
      this.$('.back').addEventListener('click', () => {
        keep({email: this.email})
        this._show('ask')
      })
      this.$('#email').addEventListener('input', e => keep({email: e.target.value}))
      const {email, request} = kept()
      if (email) this.$('#email').value = email
      if (new URLSearchParams(location.search).get('signin') === 'not-listed') {
        this.$('.notice').hidden = false
      } else if (request) {
        Object.assign(this, {email, request})
        this._show('answer')
      }
    }

    _show(step) {
      this.$('.ask').hidden = step !== 'ask'
      this.$('.answer').hidden = step !== 'answer'
      this._wrong(step, '')
      if (step === 'answer') {
        this.$('.to').textContent = this.email
        this.$('#code').value = ''
      }
      this.$(step === 'ask' ? '#email' : '#code').focus()
    }

    _wrong(step, message) {
      this.$(`#${step}-wrong`).textContent = message
      const field = this.$(step === 'ask' ? '#email' : '#code')
      field.setAttribute('aria-invalid', String(Boolean(message)))
      if (message) field.focus()
    }

    async _post(path, body) {
      const res = await fetch(`/api/signin/${path}`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', Accept: 'application/json'},
        body: JSON.stringify(body),
      })
      if (!res.ok) throw Object.assign(new Error('signin'), {status: res.status})
      return res.json()
    }

    async _busy(form, work) {
      const go = this.$(`.${form} .go`)
      go.disabled = true
      try {
        await work()
      } catch (e) {
        this._wrong(form, form === 'answer' && e.status === 403
          ? 'That code didn’t work. Check the numbers, or send another code.'
          : 'We couldn’t reach the family site. Check your internet and try again.')
      } finally {
        go.disabled = false
      }
    }

    _ask(e) {
      e.preventDefault()
      const email = this.$('#email').value.trim()
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        this._wrong('ask', 'Enter your full email address, like name@example.com.')
        return
      }
      this._busy('ask', () => this._send(email))
    }

    _again() {
      this._busy('answer', () => this._send(this.email))
    }

    async _send(email) {
      const {id} = await this._post('code', {email})
      Object.assign(this, {email, request: id})
      keep({email, request: id})
      this._show('answer')
    }

    _answer(e) {
      e.preventDefault()
      const code = this.$('#code').value.replace(/\D/g, '')
      if (code.length !== 6) {
        this._wrong('answer', 'Enter all 6 numbers from the email.')
        return
      }
      this._busy('answer', async () => {
        const {next} = await this._post('verify', {id: this.request, code})
        forget()
        location.assign(next)
      })
    }
  }

  const define = customElements.define.bind(customElements)
  customElements.define = (name, cls, opts) =>
    define(name, name === 'grampsjs-login' ? FamilySignin : cls, opts)
})() } catch (e) { console.error('family sign-in page', e) }
