<template>
  <div
    v-if="isNavigating"
    class="route-progress-bar"
    role="progressbar"
    aria-label="Loading page"
  ></div>
  <router-view v-slot="{ Component }">
    <transition name="fade" mode="out-in">
      <component :is="Component" />
    </transition>
  </router-view>
  <Toast />
</template>

<script setup lang="ts">
import Toast from '@/components/Toast.vue'
import { isNavigating } from '@/router'
</script>

<style>
.route-progress-bar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  background: var(--accent, var(--c-primary, #3b82f6));
  z-index: var(--z-toast);
  pointer-events: none;
  transform-origin: left center;
  animation: route-progress 1.2s ease-in-out infinite;
}
@keyframes route-progress {
  0% { transform: scaleX(0.08); opacity: 0.85; }
  50% { transform: scaleX(0.65); opacity: 1; }
  100% { transform: scaleX(0.95); opacity: 0.7; }
}
.fade-enter-active, .fade-leave-active { transition: opacity 0.15s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
#app { height: 100vh; }
</style>