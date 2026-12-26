<!-- contract: G11-C5 -->
<template>
  <footer class="list-footer">
    <div class="footer-links">
      <a
        href="https://github.com/randomgitsrc/recteon"
        target="_blank"
        rel="noopener noreferrer"
        class="footer-link"
      >
        <svg class="footer-icon" viewBox="0 0 24 24" fill="currentColor">
          <path d="M12 0c-6.626 0-12 5.373-12 12 0 5.302 3.438 9.8 8.207 11.387.599.111.793-.261.793-.577v-2.234c-3.338.726-4.033-1.416-4.033-1.416-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.729.083-.729 1.205.084 1.839 1.237 1.839 1.237 1.07 1.834 2.807 1.304 3.492.997.107-.775.418-1.305.762-1.604-2.665-.305-5.467-1.334-5.467-5.931 0-1.311.469-2.381 1.236-3.221-.124-.303-.535-1.524.117-3.176 0 0 1.008-.322 3.301 1.23.957-.266 1.983-.399 3.003-.404 1.02.005 2.047.138 3.006.404 2.291-1.552 3.297-1.23 3.297-1.23.653 1.653.242 2.874.118 3.176.77.84 1.235 1.911 1.235 3.221 0 4.609-2.807 5.624-5.479 5.921.43.372.823 1.102.823 2.222v3.293c0 .319.192.694.801.576 4.765-1.589 8.199-6.086 8.199-11.386 0-6.627-5.373-12-12-12z"/>
        </svg>
        <span class="footer-link-label">GitHub</span>
      </a>
      <a
        href="https://pypi.org/project/recteon/"
        target="_blank"
        rel="noopener noreferrer"
        class="footer-link"
      >
        <svg class="footer-icon pypi-icon" viewBox="0 0 24 24" fill="currentColor">
          <path d="M12.026 0L6.018 3.5v3.5h11.976V3.5L12.026 0zM18.034 7H6.018v10l6.008 3.5L18.034 17V7z"/>
        </svg>
        <span class="footer-link-label">PyPI</span>
      </a>
      <a
        href="https://www.npmjs.com/package/@recteon/mcp-server"
        target="_blank"
        rel="noopener noreferrer"
        class="footer-link"
      >
        <svg class="footer-icon npm-icon" viewBox="0 0 24 24" fill="currentColor">
          <path d="M0 0v24h24V0H0zm20 20h-4v-8h-3v8H4V4h16v16z"/>
        </svg>
        <span class="footer-link-label">npm</span>
      </a>
    </div>
    <div class="footer-info">
      <span class="footer-tagline">Built for sharing what agents ship</span>
      <span class="footer-meta">
        <span class="version">v{{ appVersion }}</span>
        <span class="separator">·</span>
        <span class="copyright">© 2026 Recteon</span>
      </span>
    </div>
  </footer>
</template>

<script setup lang="ts">
defineProps<{
  appVersion: string
}>()
</script>

<style scoped>
.list-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-3) var(--space-5);
  border-top: 1px solid var(--c-border);
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
  flex-shrink: 0;
  flex-wrap: wrap;
  background: color-mix(in srgb, var(--c-surface) 60%, transparent);
}

.footer-links {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.footer-link {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 4px 10px;
  border-radius: var(--radius-md);
  color: var(--c-text-tertiary);
  text-decoration: none;
  font-size: var(--font-xs);
  font-weight: 500;
  line-height: 1;
  transition: color var(--transition-fast), background-color var(--transition-fast);
}

.footer-link:hover {
  color: var(--c-text);
  background: color-mix(in srgb, var(--c-text) 8%, transparent);
}

.footer-icon {
  width: 14px;
  height: 14px;
  flex-shrink: 0;
  display: block;
  vertical-align: middle;
}

.footer-link-label {
  line-height: 1;
}

.footer-info {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  line-height: 1.4;
}

.footer-tagline {
  color: var(--c-text-secondary);
  font-weight: 500;
  letter-spacing: 0.01em;
}

.footer-meta {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  color: var(--c-text-tertiary);
}

.footer-meta .version {
  font-family: var(--font-mono);
  color: var(--c-text-secondary);
}

.footer-meta .separator {
  opacity: 0.5;
  font-family: Inter, -apple-system, sans-serif;
}

.footer-meta .copyright {
  opacity: 0.85;
}

@media (max-width: 640px) {
  .list-footer {
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-3);
    padding: var(--space-4) var(--space-3);
  }
  .footer-links {
    justify-content: center;
    flex-wrap: wrap;
    gap: var(--space-1);
  }
  .footer-link {
    padding: 6px 10px;
  }
  .footer-info {
    align-items: center;
    text-align: center;
  }
}
</style>
