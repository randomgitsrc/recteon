<template>
  <div class="rect-annotator" data-testid="image-rect-annotator">
    <div
      ref="surfaceRef"
      class="rect-surface"
      data-testid="image-rect-surface"
      role="application"
      aria-label="拖拽框选图片区域或使用下方坐标输入框"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
    >
      <img
        v-if="imageUrl"
        :src="imageUrl"
        alt="标注目标图片预览"
        class="rect-image"
        draggable="false"
      />
      <div v-else class="rect-placeholder">
        拖拽此处绘制归一化区域 [0, 1]，或在下方直接输入 x / y / w / h 坐标
      </div>
      <div
        v-if="hasValidRect"
        class="rect-overlay"
        data-testid="image-rect-overlay"
        :style="overlayStyle"
      />
    </div>

    <div class="rect-inputs">
      <label class="rect-field">
        <span>x</span>
        <input
          type="number"
          min="0"
          max="1"
          step="0.01"
          :value="modelValue.x"
          data-testid="rect-input-x"
          @input="onFieldInput('x', $event)"
        />
      </label>
      <label class="rect-field">
        <span>y</span>
        <input
          type="number"
          min="0"
          max="1"
          step="0.01"
          :value="modelValue.y"
          data-testid="rect-input-y"
          @input="onFieldInput('y', $event)"
        />
      </label>
      <label class="rect-field">
        <span>w</span>
        <input
          type="number"
          min="0.01"
          max="1"
          step="0.01"
          :value="modelValue.w"
          data-testid="rect-input-w"
          @input="onFieldInput('w', $event)"
        />
      </label>
      <label class="rect-field">
        <span>h</span>
        <input
          type="number"
          min="0.01"
          max="1"
          step="0.01"
          :value="modelValue.h"
          data-testid="rect-input-h"
          @input="onFieldInput('h', $event)"
        />
      </label>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

export interface NormalizedRect {
  x: number
  y: number
  w: number
  h: number
}

const props = withDefaults(defineProps<{
  modelValue: NormalizedRect
  imageUrl?: string | null
}>(), {
  imageUrl: null,
})

const emit = defineEmits<{
  'update:modelValue': [value: NormalizedRect]
}>()

const surfaceRef = ref<HTMLElement | null>(null)
const dragStart = ref<{ x: number; y: number } | null>(null)

function clamp01(val: number): number {
  if (!Number.isFinite(val)) return 0
  return Math.max(0, Math.min(1, Number(val.toFixed(4))))
}

const hasValidRect = computed(() => props.modelValue.w > 0 && props.modelValue.h > 0)

const overlayStyle = computed(() => ({
  left: `${props.modelValue.x * 100}%`,
  top: `${props.modelValue.y * 100}%`,
  width: `${props.modelValue.w * 100}%`,
  height: `${props.modelValue.h * 100}%`,
}))

function toRelativePoint(ev: PointerEvent): { x: number; y: number } | null {
  const el = surfaceRef.value
  if (!el) return null
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return null
  return {
    x: clamp01((ev.clientX - rect.left) / rect.width),
    y: clamp01((ev.clientY - rect.top) / rect.height),
  }
}

function onPointerDown(ev: PointerEvent): void {
  const pt = toRelativePoint(ev)
  if (!pt) return
  dragStart.value = pt
  ;(ev.currentTarget as HTMLElement | null)?.setPointerCapture?.(ev.pointerId)
}

function onPointerMove(ev: PointerEvent): void {
  if (!dragStart.value) return
  const pt = toRelativePoint(ev)
  if (!pt) return
  const x = clamp01(Math.min(dragStart.value.x, pt.x))
  const y = clamp01(Math.min(dragStart.value.y, pt.y))
  const w = clamp01(Math.abs(pt.x - dragStart.value.x))
  const h = clamp01(Math.abs(pt.y - dragStart.value.y))
  emit('update:modelValue', { x, y, w, h })
}

function onPointerUp(): void {
  dragStart.value = null
}

function onFieldInput(field: keyof NormalizedRect, ev: Event): void {
  const raw = Number((ev.target as HTMLInputElement).value)
  const val = clamp01(raw)
  emit('update:modelValue', {
    ...props.modelValue,
    [field]: val,
  })
}
</script>

<style scoped>
.rect-annotator {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.rect-surface {
  position: relative;
  width: 100%;
  min-height: 110px;
  border: 1px dashed var(--c-border-strong, var(--c-border));
  border-radius: 6px;
  background: var(--c-surface-lower);
  overflow: hidden;
  cursor: crosshair;
  touch-action: none;
  display: flex;
  align-items: center;
  justify-content: center;
  user-select: none;
}

.rect-image {
  display: block;
  width: 100%;
  height: auto;
  max-height: 220px;
  object-fit: contain;
  pointer-events: none;
}

.rect-placeholder {
  padding: 12px;
  font-size: 11px;
  color: var(--c-text-tertiary);
  text-align: center;
  line-height: 1.4;
}

.rect-overlay {
  position: absolute;
  border: 2px solid var(--c-accent);
  background: rgba(59, 130, 246, 0.16);
  pointer-events: none;
  box-sizing: border-box;
}

.rect-inputs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.rect-field {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  color: var(--c-text-secondary);
  font-family: var(--font-mono);
}

.rect-field input {
  width: 100%;
  padding: 4px 6px;
  border: 1px solid var(--c-border);
  border-radius: 4px;
  background: var(--c-surface);
  color: var(--c-text);
  font-size: 12px;
  font-family: var(--font-mono);
}
</style>
