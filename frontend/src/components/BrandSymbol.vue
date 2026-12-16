<template>
  <svg :width="size" :height="size" viewBox="0 -30 160 160" fill="var(--accent-color)" aria-hidden="true" focusable="false"><path d="M37 47 C48 22 67 9 92 9 H120 C134 9 146 8 155 4 C139 29 119 43 94 43 H68 C55 43 45 44 37 47Z"/><path d="M5 95 C25 66 43 56 68 56 H94 C108 56 121 53 130 47 C114 76 95 93 70 93 H37 C24 93 13 94 5 95Z"/></svg>
</template>
<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 28 })
</script>
