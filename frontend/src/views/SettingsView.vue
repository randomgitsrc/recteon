<template>
  <div v-if="authState === 'authenticated'" class="settings-page" data-testid="settings-page">
    <header class="settings-header">
      <router-link to="/" class="settings-logo">
        <svg width="28" height="28" viewBox="0 0 32 32" fill="none"><rect x="2" y="2" width="28" height="28" rx="7" fill="var(--c-accent)"/><path d="M10 23V9h6.2a4.2 4.2 0 0 1 0 8.4H10m5.4 0L21 23" stroke="var(--text-on-accent)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/><rect x="20.5" y="7.5" width="4" height="4" rx="1" fill="var(--c-bg)"/></svg>
        <span class="settings-logo-word">Recteon</span>
      </router-link>
      <div class="settings-actions">
        <ThemeToggle />
      </div>
    </header>

    <div class="settings-body">
      <nav class="tab-nav desktop-only">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          :data-testid="`tab-${tab.key}`"
          :class="['tab-btn', { active: activeTab === tab.key }]"
          @click="activeTab = tab.key"
        >
          {{ tab.label }}
        </button>
      </nav>

      <div class="tab-content desktop-only">
        <ProfileTab v-if="activeTab === 'profile'" />
        <SecurityTab v-else-if="activeTab === 'security'" />
        <ApiKeySettingsTab v-else-if="activeTab === 'apikeys'" />
        <AuthorizedAppsTab v-else-if="activeTab === 'authorized-apps'" />
        <UserManagerTab v-else-if="activeTab === 'user-manager'" />
      </div>

      <div class="mobile-stacked mobile-only">
        <section class="mobile-section">
          <h2 class="mobile-section-title">Profile</h2>
          <ProfileTab />
        </section>
        <section class="mobile-section">
          <h2 class="mobile-section-title">Security</h2>
          <SecurityTab />
        </section>
        <section class="mobile-section">
          <h2 class="mobile-section-title">API Keys</h2>
          <ApiKeySettingsTab />
        </section>
        <section class="mobile-section" data-testid="mobile-section-authorized-apps">
          <h2 class="mobile-section-title">已授权应用</h2>
          <AuthorizedAppsTab />
        </section>
        <section v-if="isAdmin" class="mobile-section">
          <h2 class="mobile-section-title">用户管理</h2>
          <UserManagerTab />
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, toRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { useAuthStore } from '@/stores/auth'
import ThemeToggle from '@/components/ThemeToggle.vue'
import ProfileTab from '@/components/settings/ProfileTab.vue'
import SecurityTab from '@/components/settings/SecurityTab.vue'
import ApiKeySettingsTab from '@/components/settings/ApiKeySettingsTab.vue'
import AuthorizedAppsTab from '@/components/settings/AuthorizedAppsTab.vue'
import UserManagerTab from '@/components/settings/UserManagerTab.vue'

const authStore = useAuthStore()
const authState = toRef(authStore, 'authState')
const { isAdmin } = storeToRefs(authStore)
const route = useRoute()
const router = useRouter()

const validTabs = ['profile', 'security', 'apikeys', 'authorized-apps', 'user-manager'] as const
type TabName = typeof validTabs[number]

const tabs = computed(() => {
  const base: { key: TabName; label: string }[] = [
    { key: 'profile', label: 'Profile' },
    { key: 'security', label: 'Security' },
    { key: 'apikeys', label: 'API Keys' },
    { key: 'authorized-apps', label: 'Authorized Apps' },
  ]
  if (isAdmin.value) base.push({ key: 'user-manager', label: '用户管理' })
  return base
})

function resolveTab(tab: string | undefined | null): TabName {
  if (tab === 'user-manager' && !isAdmin.value) return 'profile'
  return validTabs.includes(tab as TabName) ? (tab as TabName) : 'profile'
}

const tabOverride = ref<TabName | null>(null)

watch(() => route.query.tab, () => {
  tabOverride.value = null
})

const activeTab = computed<TabName>({
  get: () => resolveTab(tabOverride.value ?? (route.query.tab as string)),
  set: (tab: TabName) => {
    tabOverride.value = tab
    router.replace({ query: { tab } })
  },
})
</script>

<style scoped>
.settings-page { min-height: 100vh; background: var(--c-bg); display: flex; flex-direction: column; }

.settings-header {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  background: var(--c-surface);
  border-bottom: 1px solid var(--c-border);
  padding: 0 var(--space-5);
  height: var(--header-height);
  flex-shrink: 0;
}

.settings-logo {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  text-decoration: none;
  flex-shrink: 0;
}

.settings-logo-word {
  font-size: 20px;
  font-weight: 700;
  color: var(--c-text);
  letter-spacing: -0.02em;
}

.settings-logo:hover .settings-logo-word { color: var(--c-accent); }

.settings-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.settings-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  max-width: 800px;
  margin: 0 auto;
  width: 100%;
  padding: var(--space-4);
}

.tab-nav {
  display: flex;
  gap: var(--space-1);
  border-bottom: 1px solid var(--c-border);
  margin-bottom: var(--space-4);
}

.tab-btn {
  padding: var(--space-2) var(--space-4);
  background: none;
  border: none;
  border-bottom: 2px solid transparent;
  color: var(--c-text-secondary);
  font-size: var(--font-md);
  font-weight: 500;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}

.tab-btn:hover { color: var(--c-text); }
.tab-btn.active { color: var(--c-accent); border-bottom-color: var(--c-accent); }

.tab-content { flex: 1; }

.mobile-section {
  margin-bottom: var(--space-5);
  padding-bottom: var(--space-5);
  border-bottom: 1px solid var(--c-border);
}

.mobile-section:last-child { border-bottom: none; }

.mobile-section-title {
  font-size: var(--font-lg);
  font-weight: 600;
  color: var(--c-text);
  margin: 0 0 var(--space-3);
}

.desktop-only { display: block; }
.mobile-only { display: none; }

@media (max-width: 640px) {
  .desktop-only { display: none; }
  .mobile-only { display: block; }
}
</style>
