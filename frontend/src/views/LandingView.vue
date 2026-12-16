<template>
  <div class="stage">
    

    <div class="wrap">
      <nav>
        <router-link to="/" class="brand">
          <BrandSymbol :size="28" />
          <span class="word">Recteon</span><span v-if="officialHub" class="instance-badge">Hub</span>
        </router-link>
        <div class="nav-links">
          <a href="https://github.com/randomgitsrc/recteon" target="_blank" rel="noopener">GitHub</a>
          <a href="https://pypi.org/project/recteon/" target="_blank" rel="noopener" class="hide-narrow">PyPI</a>
          <a href="https://www.npmjs.com/package/@recteon/mcp-server" target="_blank" rel="noopener" class="hide-narrow">npm</a>
          <a href="https://github.com/randomgitsrc/recteon/blob/main/CHANGELOG.md" target="_blank" rel="noopener" class="hide-narrow">Changelog</a>
        </div>
        <div class="nav-cta">
          <AuthButton v-if="authState === 'anonymous'" page-type="marketing" @sign-in="showLogin = true" />
          <UserMenu v-else-if="authState === 'authenticated'" @logout="handleLogout" />
          <ThemeToggle />
        </div>
      </nav>

      <!-- HERO -->
      <section class="hero">
        <span class="eyebrow" data-testid="instance-identity">{{ instanceLabel }}</span>
        <h1>{{ officialHub ? "Explore digital work." : "Digital work, ready to explore." }}</h1>
        <p class="sub">{{ officialHub ? "Discover public creations, or sign in to publish your own work on the official hosted instance." : "Browse shared documents, code, data and interactive work on this instance. Sign in to publish and manage your own entries." }}</p>
        <div class="hero-cta">
          <router-link to="/explore" class="btn btn-primary">Browse public</router-link>
          <span class="cmd"><span><span class="pr">$</span> pipx install recteon</span>
            <span class="copy" title="Copy" @click="copyCmd('pipx install recteon')">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>
            </span>
          </span>
        </div>
        <p v-if="officialHub" class="hero-note"><a href="https://recteon.com/">About Recteon and self-hosting ↗</a></p><p class="hero-note">Using an agent or another application? <a href="#access">Connection guide →</a></p>

        <details class="instance-demo"><summary>Preview how entries are presented (illustrative example)</summary><div class="preview-wrap">
          <div class="window">
            <div class="titlebar">
              <span class="dots"><i style="background:#ff5f57"/><i style="background:#febc2e"/><i style="background:#28c840"/></span>
              <span class="urlbar">Illustrative example · {{ heroView === "human" ? "agent-runbook" : "JSON" }}</span>
              <div class="view-toggle" role="tablist" aria-label="Hero artifact surface view">
                <button
                  type="button"
                  role="tab"
                  data-testid="hero-tab-human"
                  class="toggle-btn"
                  :class="{ active: heroView === 'human' }"
                  :aria-selected="heroView === 'human'"
                  @click="setHeroView('human')"
                >
                  Human View
                </button>
                <button
                  type="button"
                  role="tab"
                  data-testid="hero-tab-agent"
                  class="toggle-btn"
                  :class="{ active: heroView === 'agent' }"
                  :aria-selected="heroView === 'agent'"
                  @click="setHeroView('agent')"
                >
                  Agent JSON
                </button>
              </div>
            </div>

            <!-- HUMAN VIEW -->
            <div v-if="heroView === 'human'" class="viewer" data-testid="hero-human-view">
              <div class="filetree">
                <div class="ft-h">Files</div>
                <div class="ft-row active">README.md</div>
                <div class="ft-row">architecture.mmd</div>
                <div class="ft-row">auth.py</div>
                <div class="ft-row">schema.svg</div>
                <div class="ft-row">metrics.csv</div>
                <div class="ft-row">index.html</div>
              </div>
              <div class="doc">
                <div class="md-h1">Agent Runbook</div>
                <div class="md-meta">README.md · rendered with Mermaid</div><p class="md-meta">Rendered for humans. Structured for agents.</p>
                <div class="md-p">The planner loops until the task reads complete. Every step is logged, rendered and published to Recteon — for humans and agents to review.</div>
                <div class="diagram">
                  <span class="node">Plan</span><span class="arrow"></span><span class="node">Act</span><span class="arrow"></span><span class="node">Observe</span>
                </div>
                <div class="md-code"><span class="cm"># fenced code, diagrams &amp; SVG all render inline</span><br/><span class="kw">def</span> <span class="fn">step</span>(state): <span class="kw">return</span> plan(state)</div>
              </div>
            </div>

            <!-- AGENT JSON VIEW -->
            <div v-else class="agent-json-panel" data-testid="hero-agent-json">
              <div class="agent-json-bar">
                <div class="agent-badges">
                  <span class="agent-badge">MCP Resource · <code>{{ agentJsonPayload.mcp_resource }}</code></span>
                  <span class="agent-badge">Raw Markdown · <code>/agent-runbook.md</code></span>
                </div>
                <button
                  type="button"
                  class="copy-pill"
                  data-testid="copy-hero-json"
                  @click="copyAgentJson()"
                >
                  {{ heroJsonCopied ? 'Copied JSON' : 'Copy JSON' }}
                </button>
              </div>
              <pre class="agent-json-code">{{ agentJsonFormatted }}</pre>
            </div>
          </div>
        </div>
      </details></section>

      <!-- ACCESS: TWO FRONT DOORS + REMOTE MCP ONE-CLICK ONBOARDING -->
      <section class="access" id="access">
        <div class="sec-head">
          <span class="eyebrow"><span class="dot"></span>Connect your tools</span>
          <h2>Connect and publish.</h2>
          <p>Use the CLI, REST API or MCP to publish and retrieve work on this instance.</p><div class="instance-address"><span>Instance address</span><code data-testid="instance-address">{{ instanceOrigin }}</code><button type="button" class="btn btn-ghost btn-sm" @click="copyCmd(instanceOrigin)">Copy address</button></div>
        </div>
        <div class="door-grid">
          <div class="door">
            <span class="tag"><span class="dot"></span>recteon · CLI &amp; app</span>
            <h3>From your terminal</h3>
            <p>You, your scripts and your CI install the CLI or open the web app, authenticate via <code>recteon login</code>, drop in code, docs or data, and get a shareable link back in milliseconds.</p>
            <span class="cmd"><span><span class="pr">$</span> pipx install recteon</span>
              <span class="copy" title="Copy" @click="copyCmd('pipx install recteon')"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg></span>
            </span>
            <span class="who">Best for developers, teams &amp; CI pipelines</span>
          </div>
          <div class="door" data-testid="remote-mcp-guide">
            <span class="tag"><span class="dot"></span>recteon-mcp · Remote &amp; Local MCP</span>
            <h3>{{ officialHub ? "Remote MCP onboarding" : "Connect an MCP client" }}</h3><p v-if="!officialHub">MCP is a separately configured service. Enter its configured URL; the web address is not automatically an MCP endpoint.</p><p v-else>{{ activeMcpOption.description }}</p>

            <div class="mcp-tabs" role="tablist" aria-label="MCP client setup">
              <button
                v-for="opt in mcpOptions"
                :key="opt.id"
                type="button"
                role="tab"
                class="mcp-tab"
                :class="{ active: activeMcpTab === opt.id }"
                :data-testid="`mcp-tab-${opt.id}`"
                :aria-selected="activeMcpTab === opt.id"
                @click="setMcpTab(opt.id)"
              >
                {{ opt.label }}
              </button>
            </div>

            <div v-if="!officialHub && activeMcpTab !== 'local-stdio'" class="instance-mcp-fields">
              <label for="instance-mcp-url">MCP service URL</label>
              <input id="instance-mcp-url" v-model="remoteEndpoint" type="url" placeholder="http://your-host:33333/mcp" />
              <label for="instance-mcp-auth">Authentication configured by administrator</label>
              <select id="instance-mcp-auth" v-model="remoteAuth"><option value="api-key">API key</option><option value="oauth">OAuth (if enabled)</option></select>
            </div>
            <p v-if="activeMcpTab === 'local-stdio'">Configure the local MCP process to use this instance address and your instance credentials before publishing. See the MCP documentation.</p>
            <div class="mcp-snippet-box">
              <div class="mcp-snippet-head">
                <span class="mcp-transport">{{ activeMcpTab === 'local-stdio' ? 'Local process' : 'Streamable HTTP' }}</span>
                <button
                  type="button"
                  class="copy-pill"
                  data-testid="copy-mcp-config"
                  :disabled="!connectionReady" @click="copyConnectionSnippet()"
                >
                  {{ connectionCopied ? 'Copied!' : 'Copy snippet' }}
                </button>
              </div>
              <pre class="mcp-snippet-code">{{ connectionSnippet }}</pre>
            </div>
            <span class="who">Use OAuth only when configured, or an instance API key. Consult your MCP service configuration.</span>
          </div>
        </div>
      </section>

      <details class="instance-about"><summary>About Recteon · supported formats and examples</summary>
      <!-- FORMATS -->
      <section class="formats">
        <div class="sec-head">
          <span class="eyebrow"><span class="dot"></span>Renders everything they make</span>
          <h2>Not just code.</h2>
          <p>Agents emit far more than Python. Recteon renders the whole spread — prose, diagrams, markup, vectors and data — each in its native, legible form.</p>
        </div>
        <div class="fmt-grid">
          <div class="fmt"><div class="render" v-html="codeFmt"/><div class="lbl"><div class="name">Code</div><div class="types">40+ languages · highlighted</div></div></div>
          <div class="fmt"><div class="render" v-html="mdFmt"/><div class="lbl"><div class="name">Markdown</div><div class="types">GFM · math · footnotes</div></div></div>
          <div class="fmt"><div class="render" v-html="diagramFmt"/><div class="lbl"><div class="name">Diagrams</div><div class="types">Mermaid · PlantUML</div></div></div>
          <div class="fmt"><div class="render" v-html="htmlFmt"/><div class="lbl"><div class="name">HTML &amp; web</div><div class="types">Live, sandboxed preview</div></div></div>
          <div class="fmt"><div class="render" v-html="svgFmt"/><div class="lbl"><div class="name">SVG &amp; images</div><div class="types">PNG · JPG · SVG · WebP</div></div></div>
          <div class="fmt"><div class="render" v-html="dataFmt"/><div class="lbl"><div class="name">Data</div><div class="types">JSON · CSV · tables</div></div></div>
        </div>
      </section>

      <!-- FEATURES -->
      <section class="features">
        <div class="sec-head">
          <span class="eyebrow"><span class="dot"></span>Why Recteon</span>
          <h2>Built for how agents ship.</h2>
          <p>Agents produce faster than anyone can read. Recteon is the layer that makes their output legible — and shareable.</p>
        </div>
        <div class="feat-grid">
          <div class="feat">
            <span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/></svg></span>
            <h3>Publish from anywhere</h3>
            <p>One <code>recteon create</code>, REST call or MCP tool and your artifact is live in milliseconds — the MCP server ships a full toolset (create, list, delete, publish, team-aware) for Claude, Cursor or any client.</p>
          </div>
          <div class="feat">
            <span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/></svg></span>
            <h3>Read by humans and agents</h3>
            <p>Every view is clean for people and structured for machines — fetch the same URL back as rendered HTML, Markdown or JSON. Full-text search finds it again in seconds. One artifact, two audiences.</p>
          </div>
          <div class="feat">
            <span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/></svg></span>
            <h3>Shareable by link</h3>
            <p>Public or private, with optional expiry, <code>rc_live_</code> access keys and star-to-keep — archived entries stay recoverable, not deleted. One URL your teammates — and other agents — can open and read.</p>
          </div>
        </div>

        <div class="flow">
          <div class="step"><div class="k">01 / CREATE</div><div class="t">Agent publishes</div><div class="d">CLI, API or MCP pushes code, docs or data to Recteon.</div></div>
          <div class="step"><div class="k">02 / RENDER</div><div class="t">Recteon formats</div><div class="d">Highlighted, structured, searchable — instantly.</div></div>
          <div class="step"><div class="k">03 / VIEW</div><div class="t">Anyone reads</div><div class="d">A single link, legible to humans and agents alike.</div></div>
        </div>
      </section>

      <!-- TEAMS -->
      <section class="teams">
        <div class="sec-head">
          <span class="eyebrow"><span class="dot"></span>Shared with your crew</span>
          <h2>Team output, one place.</h2>
          <p>Published artifacts can live inside a team — visible to its members, hidden from everyone else. Owners add members, members read and exit; the same viewer, scoped per team.</p>
        </div>
        <div class="teams-grid">
          <div class="team-bit"><span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg></span><h3>Team-scoped visibility</h3><p>Entries with a team stay private to that crew — no global leakage, no public by accident.</p></div>
          <div class="team-bit"><span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6"/><path d="M22 11h-6"/></svg></span><h3>Owner-managed membership</h3><p>Team owners invite and remove members; admins never take over team scope.</p></div>
          <div class="team-bit"><span class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg></span><h3>Agent-ready in teams</h3><p>MCP listTeams + team-scoped publish let agents route output to the right crew automatically.</p></div>
        </div>
      </section>

      </details>
      <!-- CTA BAND -->
      <section class="cta-band">
        <h2>Explore this Recteon instance.</h2>
        <p>Browse public entries or consult the project documentation.</p>
        <div class="hero-cta">
          <router-link to="/explore" class="btn btn-primary">Browse public</router-link>
          <a href="https://github.com/randomgitsrc/recteon" target="_blank" rel="noopener" class="btn btn-ghost">Read the docs</a>
        </div>
      </section>
    </div>

    <footer>
      <div class="wrap foot">
        <router-link to="/" class="brand">
          <BrandSymbol :size="22" />
          <span class="word">Recteon</span>
        </router-link>
        <div class="links">
          <a href="https://github.com/randomgitsrc/recteon" target="_blank" rel="noopener">GitHub</a>
          <a href="https://pypi.org/project/recteon/" target="_blank" rel="noopener">PyPI</a>
          <a href="https://www.npmjs.com/package/@recteon/mcp-server" target="_blank" rel="noopener">npm</a>
          <a href="https://github.com/randomgitsrc/recteon/blob/main/CHANGELOG.md" target="_blank" rel="noopener">Changelog</a>
        </div>
        <div class="meta"><span class="v">v{{ appVersion }}</span><span>·</span><span>© {{ currentYear }} Recteon</span></div>
      </div>
    </footer>

    <LoginDialog v-model:visible="showLogin" :allow-registration="true" />
  </div>
</template>

<script setup lang="ts">
import BrandSymbol from "@/components/BrandSymbol.vue"
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { useAuthStore } from '@/stores/auth'
import { useLandingHero } from '@/composables/useLandingHero'
import LoginDialog from '@/components/LoginDialog.vue'
import ThemeToggle from '@/components/ThemeToggle.vue'
import AuthButton from '@/components/AuthButton.vue'
import UserMenu from '@/components/UserMenu.vue'

const router = useRouter()
const authStore = useAuthStore()
const { authState } = storeToRefs(authStore)
const showLogin = ref(false)
const deploymentMode = ref<'cloud' | 'self-hosted' | 'unknown'>('unknown')
const instanceOrigin = window.location.origin
const officialHub = computed(() => deploymentMode.value === 'cloud' && instanceOrigin === 'https://hub.recteon.com')
const remoteEndpoint = ref('')
const remoteAuth = ref<'api-key' | 'oauth'>('api-key')
const remoteUrl = computed(() => {
  if (officialHub.value) return 'https://hub.recteon.com/mcp'
  try {
    const url = new URL(remoteEndpoint.value.trim())
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password && !url.hash && !url.search ? url.href : ''
  } catch { return '' }
})
const connectionReady = computed(() => activeMcpTab.value === 'local-stdio' || !!remoteUrl.value)
const connectionSnippet = computed(() => {
  if (activeMcpTab.value === 'local-stdio') return 'npx -y @recteon/mcp-server'
  if (!remoteUrl.value) return 'Enter the MCP service URL configured by your administrator.'
  if (activeMcpTab.value === 'claude-code') {
    const quoted = "'" + remoteUrl.value.replace(/'/g, "'\\''") + "'"
    return 'claude mcp add --transport http recteon ' + quoted + (officialHub.value || remoteAuth.value === 'oauth' ? '' : ' --header "Authorization: Bearer YOUR_INSTANCE_API_KEY"')
  }
  return JSON.stringify({ mcpServers: { recteon: { url: remoteUrl.value, ...(officialHub.value || remoteAuth.value === 'oauth' ? {} : { headers: { Authorization: 'Bearer YOUR_INSTANCE_API_KEY' } }) } } }, null, 2)
})
const instanceLabel = computed(() => officialHub.value ? 'Official Hub' : deploymentMode.value === 'self-hosted' ? 'Self-hosted instance' : 'Recteon instance')
async function loadDeploymentMode() {
  try {
    const response = await fetch('/api/v1/config/mode', { credentials: 'same-origin' })
    if (!response.ok) return
    const data = await response.json()
    if (data.mode === 'cloud' || data.mode === 'self-hosted') deploymentMode.value = data.mode
  } catch { /* neutral instance identity on unavailable configuration */ }
}

const {
  heroView,
  heroJsonCopied,
  agentJsonPayload,
  agentJsonFormatted,
  setHeroView,
  copyAgentJson,
  mcpOptions,
  activeMcpTab,
  activeMcpOption,
  setMcpTab,
} = useLandingHero()

const connectionCopied = ref(false)
watch([connectionSnippet, activeMcpTab], () => { connectionCopied.value = false })
async function copyConnectionSnippet() {
  if (!connectionReady.value) return
  try { await navigator.clipboard.writeText(connectionSnippet.value); connectionCopied.value = true } catch { connectionCopied.value = false }
}
function handleLogout() {
  authStore.logout()
}

const SEO_TITLE = 'Recteon — Publish, present and share digital work.'
const SEO_DESC = 'Browse and share documents, code, data and interactive work on this Recteon instance.'

declare const __APP_VERSION__: string
const appVersion = ref(__APP_VERSION__)
const currentYear = new Date().getFullYear()

function injectMeta() {
  document.title = SEO_TITLE
  const m = (n: string, v: string, p?: string) => { const el = document.createElement('meta'); el.setAttribute(n, v); if (p) el.setAttribute('property', p); el.setAttribute('data-recteon-landing', ''); document.head.appendChild(el) }
  m('name', 'description'); m('property', 'og:title'); m('property', 'og:description')
  document.querySelectorAll('[data-recteon-landing]').forEach(el => { if (el.getAttribute('property') === 'og:title') el.setAttribute('content', 'Recteon'); else if (el.getAttribute('property') === 'og:description' || el.getAttribute('name') === 'description') el.setAttribute('content', SEO_DESC) })
}
function removeMeta() { document.querySelectorAll('[data-recteon-landing]').forEach(el => el.remove()); document.title = 'Recteon' }

async function copyCmd(text: string) { try { await navigator.clipboard.writeText(text) } catch {} }

watch(authState, (state) => { if (state === 'authenticated') router.replace('/explore') })
onMounted(async () => {
  injectMeta()
  void loadDeploymentMode()
  await nextTick()
  if (authState.value === 'authenticated') {
    router.replace('/explore')
  }
})
onUnmounted(() => { removeMeta() })

const codeFmt = '<div style="font-family:var(--font-mono);font-size:12px;line-height:1.75">' +
  '<div style="display:flex;gap:10px;margin-bottom:1px"><span style="color:var(--c-text-tertiary);width:16px;text-align:right;user-select:none;flex:none">1</span><span><span class="kw">import</span> { chromium } <span class="kw">from</span> <span class="st">\'playwright\'</span>;</span></div>' +
  '<div style="display:flex;gap:10px;margin-bottom:1px"><span style="color:var(--c-text-tertiary);width:16px;text-align:right;user-select:none;flex:none">3</span><span><span class="kw">const</span> browser = <span class="kw">await</span> chromium.<span class="fn">connectOverCDP</span>();</span></div>' +
  '<div style="display:flex;gap:10px;margin-bottom:1px"><span style="color:var(--c-text-tertiary);width:16px;text-align:right;user-select:none;flex:none">4</span><span><span class="kw">const</span> page = <span class="kw">await</span> browser.<span class="fn">newPage</span>();</span></div>' +
  '<div style="display:flex;gap:10px;margin-bottom:1px"><span style="color:var(--c-text-tertiary);width:16px;text-align:right;user-select:none;flex:none">5</span><span>&nbsp;<span class="cm">// Navigate and screenshot</span></span></div>' +
  '<div style="display:flex;gap:10px"><span style="color:var(--c-text-tertiary);width:16px;text-align:right;user-select:none;flex:none">6</span><span><span class="kw">await</span> page.<span class="fn">goto</span>(<span class="st">\'/agent-runbook\'</span>);</span></div></div>'
const mdFmt = `<div style="font-size:13px;line-height:1.65;color:var(--c-text-secondary)"><div style="color:var(--c-text);font-size:16px;font-weight:700;margin-bottom:10px">Agent Runbook</div><div style="margin-bottom:6px">Every <b style="color:var(--c-text)">plan → act → observe</b> cycle is logged.</div><div style="margin-bottom:3px">• Rendered in real time</div><div>• Shareable by URL</div></div>`
const diagramFmt = `<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;font-family:var(--font-mono);font-size:12px"><span style="padding:7px 14px;border-radius:8px;background:rgba(77,141,255,.12);border:1px solid rgba(77,141,255,.3);color:var(--c-accent-secondary);font-weight:500">Plan</span><span style="color:var(--c-text-tertiary);font-size:10px">↓</span><span style="padding:7px 14px;border-radius:8px;background:rgba(77,141,255,.12);border:1px solid rgba(77,141,255,.3);color:var(--c-accent-secondary);font-weight:500">Act</span><span style="color:var(--c-text-tertiary);font-size:10px">↓</span><span style="padding:7px 14px;border-radius:8px;background:rgba(119,166,255,.15);border:1px solid rgba(119,166,255,.4);color:#76a6ff;font-weight:600">Ship ✓</span></div>`
const htmlFmt = `<div style="display:flex;flex-direction:column;gap:10px;justify-content:center"><div style="height:32px;border-radius:8px;border:1px solid var(--c-border-strong);background:var(--c-surface);display:flex;align-items:center;padding:0 12px;font-size:12px;color:var(--c-text-tertiary)">your-host/agent-runbook</div><div style="display:flex;gap:8px"><span style="padding:6px 14px;border-radius:7px;background:var(--c-accent);color:var(--text-on-accent);font-size:12px;font-weight:600">Open</span><span style="padding:6px 14px;border-radius:7px;border:1px solid var(--c-border-strong);color:var(--c-text-secondary);font-size:12px">Copy link</span></div></div>`
const svgFmt = '<div style="display:flex;align-items:center;justify-content:center;gap:20px">' +
  '<svg width="130" height="78" viewBox="0 0 260 156">' +
  '<rect x="10" y="45" width="60" height="30" rx="6" fill="rgba(77,141,255,.12)" stroke="rgba(77,141,255,.35)" stroke-width="1.5"/>' +
  '<text x="40" y="64" fill="var(--c-accent-secondary)" font-size="10" font-family="monospace" text-anchor="middle" font-weight="600">API</text>' +
  '<rect x="100" y="10" width="60" height="30" rx="6" fill="rgba(77,141,255,.12)" stroke="rgba(77,141,255,.35)" stroke-width="1.5"/>' +
  '<text x="130" y="29" fill="var(--c-accent-secondary)" font-size="10" font-family="monospace" text-anchor="middle" font-weight="600">Auth</text>' +
  '<rect x="100" y="78" width="60" height="30" rx="6" fill="rgba(77,141,255,.12)" stroke="rgba(77,141,255,.35)" stroke-width="1.5"/>' +
  '<text x="130" y="97" fill="var(--c-accent-secondary)" font-size="10" font-family="monospace" text-anchor="middle" font-weight="600">DB</text>' +
  '<rect x="190" y="45" width="60" height="30" rx="6" fill="rgba(119,166,255,.15)" stroke="rgba(119,166,255,.4)" stroke-width="1.5"/>' +
  '<text x="220" y="64" fill="#76a6ff" font-size="10" font-family="monospace" text-anchor="middle" font-weight="600">View</text>' +
  '<line x1="69" y1="53" x2="101" y2="22" stroke="var(--c-text-tertiary)" stroke-width="1.2"/>' +
  '<line x1="69" y1="68" x2="101" y2="87" stroke="var(--c-text-tertiary)" stroke-width="1.2"/>' +
  '<line x1="159" y1="25" x2="191" y2="55" stroke="var(--c-text-tertiary)" stroke-width="1.2"/>' +
  '<line x1="159" y1="85" x2="191" y2="65" stroke="var(--c-text-tertiary)" stroke-width="1.2"/>' +
  '</svg><span style="font-size:13px;color:var(--c-text-secondary);font-family:var(--font-mono)">arch</span></div>'
const dataFmt = `<div style="display:flex;align-items:center;justify-content:center"><div style="width:100%;display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:1px;border:1px solid var(--c-border);border-radius:7px;overflow:hidden;font-family:var(--font-mono);font-size:11px"><div style="background:rgba(77,141,255,.12);color:var(--c-accent-secondary);padding:7px 9px;font-weight:600">name</div><div style="background:rgba(77,141,255,.12);color:var(--c-accent-secondary);padding:7px 9px;font-weight:600">runs</div><div style="background:rgba(77,141,255,.12);color:var(--c-accent-secondary);padding:7px 9px;font-weight:600">ok</div><div style="background:var(--c-surface-lower);color:var(--c-text-secondary);padding:7px 9px">plan</div><div style="background:var(--c-surface-lower);color:var(--c-text-secondary);padding:7px 9px">128</div><div style="background:var(--c-surface-lower);color:#7ee787;padding:7px 9px">✓</div><div style="background:var(--c-surface-lower);color:var(--c-text-secondary);padding:7px 9px">act</div><div style="background:var(--c-surface-lower);color:var(--c-text-secondary);padding:7px 9px">96</div><div style="background:var(--c-surface-lower);color:#7ee787;padding:7px 9px">✓</div></div></div>`
</script>

<style scoped>
.stage {
  --c-hero-grad:linear-gradient(180deg,#ffffff 30%,#b9c6d4 100%);
  --c-cta-grad:linear-gradient(180deg,#fff 40%,#aebccb 100%);
  --pw-bg:#0d1117;--pw-bar:#161b22;--pw-tree:#11161e;--pw-border:rgba(255,255,255,.08);
  --pw-text:#e9eef4;--pw-meta:#6a7682;--pw-muted:#9aa7b4;
}
[data-theme="light"] .stage {
  --c-hero-grad:linear-gradient(180deg,#1f2328 30%,#656d76 100%);
  --c-cta-grad:linear-gradient(180deg,#1f2328 40%,#656d76 100%);
  --pw-bg:#ffffff;--pw-bar:#f3f4f6;--pw-tree:#f9fafb;--pw-border:rgba(0,0,0,.08);
  --pw-text:#1f2328;--pw-meta:#8c959f;--pw-muted:#656d76;
}
* { box-sizing:border-box }
.stage { position:relative;isolation:isolate;background:var(--c-bg);color:var(--c-text);font-family:Inter,-apple-system,BlinkMacSystemFont,sans-serif;-webkit-font-smoothing:antialiased;overflow-x:hidden;min-height:100vh }
a { color:inherit;text-decoration:none }
.glow { position:absolute;top:-260px;left:50%;transform:translateX(-50%);width:1100px;height:720px;z-index:-1;pointer-events:none;background:radial-gradient(50% 50% at 50% 50%,var(--c-glow) 0%,var(--c-accent-surface) 40%,transparent 70%);display:none }
.grid-bg { position:absolute;inset:0;z-index:-2;pointer-events:none;background-image:linear-gradient(var(--c-border) 1px,transparent 1px),linear-gradient(90deg,var(--c-border) 1px,transparent 1px);background-size:56px 56px;mask-image:radial-gradient(70% 55% at 50% 30%,#000 0%,transparent 75%);-webkit-mask-image:radial-gradient(70% 55% at 50% 30%,#000 0%,transparent 75%);opacity:.15 }
.wrap { max-width:1120px;margin:0 auto;padding:0 32px }

/* nav */
nav { display:flex;align-items:center;justify-content:space-between;height:72px }
.brand { display:flex;align-items:center;gap:11px }
.word { font-size:20px;font-weight:600;letter-spacing:-0.02em;color:var(--c-text) }
.nav-links { display:flex;align-items:center;gap:30px }
.nav-links a { font-size:14px;color:var(--c-text-secondary);transition:color .15s }
.nav-links a:hover { color:var(--c-text) }
.nav-cta { display:flex;align-items:center;gap:14px }

.btn { display:inline-flex;align-items:center;gap:8px;height:40px;padding:0 18px;border-radius:8px;font-size:14px;font-weight:600;font-family:Inter,-apple-system,BlinkMacSystemFont,sans-serif;cursor:pointer;border:1px solid transparent;transition:all .15s;white-space:nowrap }
.btn-primary { background:var(--c-accent);color:var(--text-on-accent);box-shadow:none }
.btn-primary:hover { background:var(--c-accent-secondary) }
.btn-ghost { background:transparent;color:var(--c-text);border-color:var(--c-border-strong) }
.btn-ghost:hover { background:var(--c-border);border-color:var(--c-text-secondary) }
.btn-sm { height:34px;padding:0 14px;font-size:13px }

/* hero */
.hero { text-align:center;padding:64px 0 0 }
.eyebrow { display:inline-flex;align-items:center;gap:10px;margin-bottom:26px;font-family:var(--font-mono);font-size:12px;font-weight:500;text-transform:uppercase;letter-spacing:.18em;color:var(--c-accent-secondary) }
.eyebrow .dot { width:6px;height:6px;border-radius:50%;background:var(--c-accent);box-shadow:none }
h1 { margin:0;font-size:68px;line-height:1.06;font-weight:700;letter-spacing:-.035em;color:var(--c-text) }
.sub { max-width:640px;margin:26px auto 0;font-size:19px;line-height:1.6;color:var(--c-text-secondary);text-wrap:balance }
.hero-cta { display:flex;align-items:center;justify-content:center;gap:14px;margin-top:36px;flex-wrap:wrap }
.cmd { display:inline-flex;align-items:center;gap:12px;height:40px;padding:0 8px 0 16px;border-radius:8px;border:1px solid var(--c-border-strong);background:var(--c-surface-lower);font-family:var(--font-mono);font-size:13.5px;color:var(--c-text) }
.pr { color:var(--c-accent-secondary) }
.copy { display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:6px;color:var(--c-text-tertiary);border:1px solid transparent;cursor:pointer }
.copy:hover { color:var(--c-text);background:var(--c-border) }
.hero-note { margin:18px 0 0;font-size:13.5px;color:var(--c-text-tertiary) }
.hero-note a { color:var(--c-accent-secondary);border-bottom:1px solid transparent;transition:border-color .15s }
.hero-note a:hover { border-color:var(--c-accent-secondary) }

/* preview window — dual-view interactive */
.preview-wrap { margin:68px auto 0;max-width:980px;perspective:1600px }
.window { border-radius:13px;overflow:hidden;border:1px solid var(--c-border-strong);background:var(--pw-bg);box-shadow:0 18px 48px -32px rgba(0,0,0,.24);text-align:left }
.titlebar { display:flex;align-items:center;justify-content:space-between;gap:12px;height:48px;padding:0 16px;background:var(--pw-bar);border-bottom:1px solid var(--pw-border) }
.dots { display:flex;gap:8px;flex:none }
.dots i { width:12px;height:12px;border-radius:50%;display:block }
.urlbar { flex:1;max-width:360px;margin:0 auto;height:28px;padding:0 10px;border-radius:6px;background:var(--pw-bg);border:1px solid var(--pw-border);display:flex;align-items:center;justify-content:center;gap:7px;font-family:var(--font-mono);font-size:12px;color:var(--pw-meta);white-space:nowrap;overflow:hidden;text-overflow:ellipsis }
.view-toggle { display:inline-flex;align-items:center;gap:4px;padding:3px;border-radius:8px;background:var(--pw-bg);border:1px solid var(--pw-border);flex:none }
.toggle-btn { height:26px;padding:0 11px;border-radius:6px;border:none;background:transparent;color:var(--pw-muted);font-family:var(--font-mono);font-size:11.5px;font-weight:600;cursor:pointer;transition:all .15s }
.toggle-btn:hover { color:var(--pw-text) }
.toggle-btn.active { background:var(--c-accent);color:var(--text-on-accent) }

.viewer { display:grid;grid-template-columns:200px 1fr;min-height:340px }
.filetree { background:var(--pw-tree);border-right:1px solid var(--pw-border);padding:14px 10px }
.ft-h { font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--pw-meta);padding:0 8px 10px;font-weight:600 }
.ft-row { display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;font-family:var(--font-mono);font-size:13px;color:var(--pw-muted) }
.ft-row.active { background:var(--c-accent-surface);color:var(--c-accent-secondary) }
.doc { padding:26px 30px;overflow:hidden }
.doc .md-h1 { font-size:22px;font-weight:700;letter-spacing:-.02em;margin:0 0 4px;color:var(--pw-text) }
.doc .md-meta { font-family:var(--font-mono);font-size:11.5px;color:var(--pw-meta);margin-bottom:18px }
.doc .md-p { font-size:14px;line-height:1.65;color:var(--pw-muted);margin:0 0 18px;max-width:54ch }
.diagram { border:1px solid var(--pw-border);border-radius:10px;background:var(--pw-bg);padding:22px;display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:0;margin-bottom:16px }
.node { padding:9px 15px;border-radius:8px;border:1px solid var(--c-accent-surface);background:var(--c-accent-surface);color:var(--c-accent-secondary);font-family:var(--font-mono);font-size:12.5px;white-space:nowrap }
.arrow { width:38px;height:2px;background:var(--c-border-strong);position:relative }
.arrow::after { content:'';position:absolute;right:-1px;top:50%;transform:translateY(-50%);border-left:6px solid var(--c-border-strong);border-top:4px solid transparent;border-bottom:4px solid transparent }
.md-code { border:1px solid var(--pw-border);border-radius:10px;background:var(--pw-bg);padding:13px 16px;font-family:var(--font-mono);font-size:12.5px;line-height:1.75;color:var(--pw-muted);white-space:pre-wrap }
.cm { color:#586573 } .kw { color:#ff7b9c } .fn { color:#6cd0ff }

/* agent json panel */
.agent-json-panel { min-height:340px;display:flex;flex-direction:column;background:var(--pw-bg) }
.agent-json-bar { display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 18px;background:var(--pw-tree);border-bottom:1px solid var(--pw-border);flex-wrap:wrap }
.agent-badges { display:flex;align-items:center;gap:10px;flex-wrap:wrap }
.agent-badge { font-family:var(--font-mono);font-size:11.5px;color:var(--pw-muted);padding:3px 9px;border-radius:6px;border:1px solid var(--pw-border);background:var(--pw-bg) }
.agent-badge code { color:var(--c-accent-secondary) }
.copy-pill { height:26px;padding:0 10px;border-radius:6px;border:1px solid var(--c-border-strong);background:var(--c-surface);color:var(--c-text);font-family:var(--font-mono);font-size:11.5px;font-weight:600;cursor:pointer;transition:all .15s }
.copy-pill:hover { border-color:var(--c-accent);color:var(--c-accent-secondary) }
.agent-json-code { margin:0;padding:18px 22px;font-family:var(--font-mono);font-size:12.5px;line-height:1.65;color:var(--pw-text);overflow-x:auto;white-space:pre }

/* access & remote mcp guide */
.access { padding:130px 0 0 }
.sec-head { text-align:center;margin-bottom:56px }
.sec-head .eyebrow { margin-bottom:18px }
.sec-head h2 { margin:0;font-size:38px;font-weight:700;letter-spacing:-.025em }
.sec-head p { margin:14px auto 0;max-width:560px;color:var(--c-text-secondary);font-size:17px;line-height:1.6 }
.door-grid { display:grid;grid-template-columns:1fr 1.2fr;gap:20px }
.door { padding:32px;border-radius:14px;border:1px solid var(--c-border);background:linear-gradient(180deg,var(--c-surface) 0%,var(--c-surface-lower) 100%);display:flex;flex-direction:column }
.door .tag { display:inline-flex;align-items:center;gap:8px;font-family:var(--font-mono);font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--c-accent-secondary) }
.door .tag .dot { width:6px;height:6px;border-radius:50%;background:var(--c-accent);box-shadow:0 0 10px var(--c-accent) }
.door h3 { margin:16px 0 9px;font-size:21px;font-weight:650;letter-spacing:-.015em }
.door p { margin:0 0 18px;font-size:14.5px;line-height:1.62;color:var(--c-text-secondary) }
.door .cmd { align-self:flex-start }
.door .who { margin-top:14px;font-size:12.5px;color:var(--c-text-tertiary) }
.door code { font-family:var(--font-mono);font-size:.92em;color:var(--c-accent-secondary) }

.mcp-tabs { display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px }
.mcp-tab { height:30px;padding:0 11px;border-radius:7px;border:1px solid var(--c-border-strong);background:var(--c-surface-lower);color:var(--c-text-secondary);font-family:var(--font-mono);font-size:11.5px;font-weight:600;cursor:pointer;transition:all .15s }
.mcp-tab:hover { color:var(--c-text);border-color:var(--c-text-secondary) }
.mcp-tab.active { background:var(--c-accent);color:var(--text-on-accent);border-color:var(--c-accent) }
.mcp-snippet-box { border:1px solid var(--c-border-strong);border-radius:10px;background:var(--pw-bg);overflow:hidden }
.mcp-snippet-head { display:flex;align-items:center;justify-content:space-between;padding:8px 12px;background:var(--pw-bar);border-bottom:1px solid var(--pw-border) }
.mcp-transport { font-family:var(--font-mono);font-size:11px;color:var(--pw-meta) }
.mcp-snippet-code { margin:0;padding:12px 14px;font-family:var(--font-mono);font-size:12.5px;line-height:1.6;color:var(--pw-text);overflow-x:auto;white-space:pre }

/* formats */
.formats { padding:120px 0 0 }
.fmt-grid { display:grid;grid-template-columns:repeat(3,1fr);gap:20px }
.fmt { border:1px solid var(--c-border);border-radius:14px;overflow:hidden;background:linear-gradient(180deg,var(--c-surface) 0%,var(--c-surface-lower) 100%);transition:border-color .2s,transform .2s;display:flex;flex-direction:column }
.fmt:hover { border-color:var(--c-border-strong);transform:translateY(-3px) }
.fmt .render { height:156px;padding:18px;background:var(--pw-bg);border-bottom:1px solid var(--c-border);overflow:hidden }
.fmt .render .bar { border-radius:3px;background:var(--c-border) }
.fmt .render .bar.hd { background:var(--c-border-strong);width:52%;height:11px;margin-bottom:13px }
.fmt .render .bar:not(.hd) { width:100%;height:7px;margin-bottom:7px }
.fmt .render .md-bullet { display:flex;gap:9px;align-items:center;margin-bottom:9px }
.fmt .render .md-bullet-dot { width:5px;height:5px;border-radius:50%;background:var(--c-accent-secondary);flex:none }
.fmt .render .md-bullet .bar { width:64%;margin:0 }
.fmt .render .vbar { width:2px;height:13px;background:var(--c-border-strong);display:block }
.fmt .render .html-box { height:36px;border-radius:8px;border:1px solid var(--c-border);background:var(--c-surface);margin-bottom:11px;width:100% }
.fmt .render .html-btn { display:inline-flex;align-self:flex-start;height:27px;padding:0 15px;align-items:center;border-radius:7px;background:var(--c-accent);color:var(--text-on-accent);font-size:12px;font-weight:600 }
.fmt .render svg { color:var(--c-accent-secondary) }
.fmt .lbl { padding:16px 20px 20px }
.fmt .lbl .name { font-size:15.5px;font-weight:650;letter-spacing:-.01em }
.fmt .lbl .types { margin-top:5px;font-family:var(--font-mono);font-size:12px;color:var(--c-text-tertiary) }
.l-table { width:100%;border-collapse:collapse;font-family:var(--font-mono);font-size:11px }
.l-table th { background:rgba(77,141,255,.12);color:var(--c-accent-secondary);padding:7px 9px;text-align:left;font-weight:600 }
.l-table td { background:#0d1117;color:var(--c-text-secondary);padding:7px 9px }
.l-table .ok { color:#7ee787 }

/* features */
.features { padding:96px 0 40px }
.feat-grid { display:grid;grid-template-columns:repeat(3,1fr);gap:20px }
.feat { padding:28px;border-radius:14px;border:1px solid var(--c-border);background:linear-gradient(180deg,var(--c-surface) 0%,var(--c-surface-lower) 100%);transition:border-color .2s,transform .2s }
.feat:hover { border-color:var(--c-border-strong);transform:translateY(-3px) }
.feat .ico { display:inline-flex;align-items:center;justify-content:center;width:44px;height:44px;border-radius:11px;background:var(--c-accent-surface);border:1px solid var(--c-accent-surface);color:var(--c-accent-secondary);margin-bottom:20px }
.feat h3 { margin:0 0 9px;font-size:18px;font-weight:650;letter-spacing:-.01em }
.feat p { margin:0;font-size:14.5px;line-height:1.62;color:var(--c-text-secondary) }
.feat code { font-family:var(--font-mono);font-size:.92em;color:var(--c-accent-secondary) }
.teams { margin-top:72px }
.teams-grid { display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-top:32px }
.team-bit { padding:28px;border-radius:14px;border:1px solid var(--c-border);background:linear-gradient(180deg,var(--c-surface) 0%,var(--c-surface-lower) 100%);transition:border-color .2s,transform .2s }
.team-bit:hover { border-color:var(--c-border-strong);transform:translateY(-3px) }
.team-bit .ico { display:inline-flex;align-items:center;justify-content:center;width:44px;height:44px;border-radius:11px;background:var(--c-accent-surface);border:1px solid var(--c-accent-surface);color:var(--c-accent-secondary);margin-bottom:20px }
.team-bit h3 { margin:0 0 9px;font-size:18px;font-weight:650;letter-spacing:-.01em }
.team-bit p { margin:0;font-size:14.5px;line-height:1.62;color:var(--c-text-secondary) }
.flow { display:flex;align-items:stretch;gap:0;margin-top:64px;border:1px solid var(--c-border);border-radius:14px;overflow:hidden }
.flow .step { flex:1;padding:26px 28px }
.flow .step+.step { border-left:1px solid var(--c-border) }
.flow .k { font-family:var(--font-mono);font-size:12px;color:var(--c-accent-secondary);letter-spacing:.06em }
.flow .t { margin-top:10px;font-size:15px;font-weight:600 }
.flow .d { margin-top:6px;font-size:13.5px;color:var(--c-text-secondary);line-height:1.55 }

/* cta band */
.cta-band { text-align:center;padding:120px 0 100px }
.cta-band h2 { font-size:46px;font-weight:700;letter-spacing:-.03em;margin:0 0 14px;background:var(--c-cta-grad);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent }
.cta-band p { color:var(--c-text-secondary);font-size:18px;margin:0 0 32px }

/* footer */
footer { border-top:1px solid var(--c-border);padding:40px 0 }
.foot { display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:20px }
.foot .links { display:flex;gap:26px;font-size:14px;color:var(--c-text-secondary) }
.foot .links a:hover { color:var(--c-text) }
.foot .meta { font-size:13px;color:var(--c-text-tertiary);display:flex;align-items:center;gap:12px }
.foot .meta .v { font-family:var(--font-mono) }

@media (max-width:860px) {
  h1 { font-size:48px }
  .hide-narrow { display:none }
  .nav-cta { gap:6px }
  .btn-sm { height:34px;padding:0 10px;font-size:13px }
  @media (max-width:380px) {
    .btn-ghost { display:none }
    .btn-sm { height:32px;padding:0 8px }
  }
  .viewer { grid-template-columns:1fr }
  .filetree { display:none }
  .feat-grid { grid-template-columns:1fr }
  .door-grid { grid-template-columns:1fr }
  .flow { flex-direction:column }
  .flow .step+.step { border-left:none;border-top:1px solid var(--c-border) }
  .sub { font-size:17px }
  .cta-band h2 { font-size:34px }
  .fmt-grid { grid-template-columns:1fr 1fr }
  .teams-grid { grid-template-columns:1fr 1fr }
}

@media (max-width:600px) {
  .fmt-grid { grid-template-columns:1fr }
  .teams-grid { grid-template-columns:1fr }
}
.hero { padding: 48px 0 24px; text-align:left; max-width: 840px; }
.hero h1 { font-size: clamp(36px, 5vw, 64px); line-height:1.1; }
.hero .sub { margin: 20px 0 0; text-wrap: initial; }
.hero .hero-cta { justify-content:flex-start; margin-top:24px; }
.hero .eyebrow { margin-bottom:16px; letter-spacing:.08em; }
.instance-demo,.instance-about { margin:24px 0; border-top:1px solid var(--c-border-strong); padding-top:16px; }
.instance-demo summary,.instance-about summary { cursor:pointer; color:var(--c-accent); font-weight:600; padding:8px 0; }
.instance-demo .preview-wrap { margin-top:20px; }
@media(max-width:640px){.hero{padding-top:28px}.hero h1{font-size:36px}.hero .sub{font-size:16px}}
.access { padding-top: 40px; }
.hero { max-width: 100%; }
.hero h1 { max-width: 800px; }
.hero .sub { max-width: 640px; }
.instance-demo summary,.instance-about summary { min-height:44px; }
.instance-badge{font-size:12px;color:var(--c-accent);border:1px solid var(--c-border-strong);border-radius:4px;padding:2px 6px}.instance-address{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:20px 0;color:var(--c-text-secondary);font-size:13px}.instance-address code{overflow-wrap:anywhere;color:var(--c-text)}
.instance-mcp-fields{display:grid;gap:8px;margin:14px 0;color:var(--c-text-secondary);font-size:13px}.instance-mcp-fields input,.instance-mcp-fields select{width:100%;padding:10px;border:1px solid var(--c-border-strong);border-radius:6px;background:var(--c-surface);color:var(--c-text);font:inherit}.copy-pill:disabled{opacity:.5;cursor:not-allowed}
</style>
