import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { ToolDefinition } from '../types.js';
import { createEntryTool } from './createEntry.js';
import { createUploadSessionTool } from './createUploadSession.js';
import { publishFilesTool } from './publishFiles.js';
import { getEntryTool } from './getEntry.js';
import { listEntriesTool } from './listEntries.js';
import { deleteEntryTool } from './deleteEntry.js';
import { listTeamsTool } from './listTeams.js';
import { getProfileTool } from './getProfile.js';
import { listAuditEventsTool } from './listAuditEvents.js';

/**
 * 根据部署模式返回工具集（详见 docs/plans/mcp-dual-mode-final-v0.7.md）
 * - local 模式：publish_files + 通用工具（不暴露 create_entry）
 * - remote 模式（默认）：create_entry + 通用工具（不暴露 publish_files）
 */
function resolveEffectiveOAuthScopes(config: ServerConfig): string[] {
  if (config.oauthScopes && config.oauthScopes.length > 0) {
    return config.oauthScopes;
  }
  if (process.env.MCP_OAUTH_SCOPES) {
    return process.env.MCP_OAUTH_SCOPES.split(/[\s,]+/).filter(Boolean);
  }
  return ['read', 'write', 'delete'];
}

export function createTools(client: RecteonClient, config: ServerConfig): ToolDefinition[] {
  const allowDelete = !(
    config.mode === 'remote' &&
    config.oauthEnabled === true &&
    !resolveEffectiveOAuthScopes(config).includes('delete')
  );

  const common: ToolDefinition[] = [
    getEntryTool(client, { recteonUrl: config.recteonUrl, publicUrl: config.publicUrl }),
    listEntriesTool(client),
    ...(allowDelete ? [deleteEntryTool(client)] : []),
    listTeamsTool(client),
    listAuditEventsTool(client),
    getProfileTool(client),
  ];

  if (config.mode === 'local') {
    return [publishFilesTool(client, config), ...common];
  }
  return [createEntryTool(client, config.publicUrl), createUploadSessionTool(client, config.publicUrl), ...common];
}

export {
  createEntryTool,
  createUploadSessionTool,
  publishFilesTool,
  getEntryTool,
  listEntriesTool,
  deleteEntryTool,
  listTeamsTool,
  listAuditEventsTool,
  getProfileTool,
};
