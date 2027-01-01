import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'
import { ref, watch } from 'vue'
import { useAuthStore } from './stores/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'landing',
    component: () => import('./views/LandingView.vue'),
  },
  {
    path: '/explore',
    name: 'explore',
    component: () => import('./views/EntryListView.vue'),
  },
  {
    path: '/publish',
    name: 'publish',
    component: () => import('./views/PublishView.vue'),
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('./views/SettingsView.vue'),
  },
  {
    path: '/settings/apikeys',
    redirect: { path: '/settings', query: { tab: 'apikeys' } },
  },
  {
    path: '/stars',
    name: 'stars',
    component: () => import('./views/StarManageView.vue'),
  },
  {
    path: '/teams',
    name: 'teams',
    component: () => import('./views/TeamsView.vue'),
  },
  {
    path: '/users/:username',
    name: 'user-entries',
    component: () => import('./views/EntryListView.vue'),
    props: (route) => ({ owner: route.params.username as string }),
  },
  {
    path: '/admin',
    name: 'admin-not-found',
    component: () => import('./views/NotFoundView.vue'),
  },
  {
    path: '/oauth/authorize',
    name: 'oauth-consent',
    component: () => import('./views/OAuthConsentView.vue'),
  },
  {
    path: '/r/:entryUid/:version',
    name: 'pinned-revision',
    component: () => import('./views/EntryDetailView.vue'),
    props: (route) => ({
      slug: '',
      entryUid: route.params.entryUid as string,
      pinnedVersion: Number(route.params.version),
    }),
  },
  {
    path: '/:slug',
    name: 'detail',
    component: () => import('./views/EntryDetailView.vue'),
    props: true,
  },
  {
    path: '/:slug/f',
    name: 'detail-zen-locked',
    component: () => import('./views/EntryDetailView.vue'),
    props: true,
    meta: { zen: 'locked' },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('./views/NotFoundView.vue'),
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) {
      return savedPosition
    }
    if (to.hash) {
      return {
        el: to.hash,
        behavior: 'smooth',
      }
    }
    return { top: 0 }
  },
})

export const isNavigating = ref(false)

export function waitForAuthInit(authStore: ReturnType<typeof useAuthStore>, ms: number): Promise<void> {
  if (!authStore.initializing) {
    return Promise.resolve()
  }
  return new Promise((resolve) => {
    let stop: (() => void) | undefined
    const timeout = setTimeout(() => {
      stop?.()
      resolve()
    }, ms)
    stop = watch(() => authStore.initializing, (val) => {
      if (!val) {
        clearTimeout(timeout)
        stop?.()
        resolve()
      }
    }, { immediate: true })
  })
}

// contract: G11-C2
export const AUTH_GUARDED_PATHS = new Set(['/publish', '/settings', '/stars', '/teams'])

router.beforeEach(async (to) => {
  isNavigating.value = true
  try {
    if (!AUTH_GUARDED_PATHS.has(to.path)) {
      return
    }
    const authStore = useAuthStore()
    if (authStore.authState === 'loading') {
      await waitForAuthInit(authStore, 5000)
    }
    if (authStore.authState !== 'authenticated') {
      return '/'
    }
  } catch (err) {
    isNavigating.value = false
    throw err
  }
})

router.afterEach(() => {
  isNavigating.value = false
})

router.onError(() => {
  isNavigating.value = false
})

export default router
