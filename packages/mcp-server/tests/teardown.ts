/**
 * Vitest global teardown - runs after all tests
 * Cleans up temporary test HOME directories.
 * Does NOT touch the user's real ~/.recteon/ configuration.
 */

import { readdirSync, rmSync } from 'fs';
import { join } from 'path';
import { tmpdir } from 'os';

export default async function () {
  return async function () {
    const prefix = 'recteon-mcp-test-home-';
    for (const entry of readdirSync(tmpdir())) {
      if (entry.startsWith(prefix)) {
        const testHome = join(tmpdir(), entry);
        rmSync(testHome, { recursive: true, force: true });
        console.log('[Test Teardown] Cleaned up temp HOME:', testHome);
      }
    }
  };
}
