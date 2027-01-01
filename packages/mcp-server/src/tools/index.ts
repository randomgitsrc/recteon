import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { ToolDefinition } from '../types.js';
import { createEntryTool } from './createEntry.js';
import { createUploadSessionTool } from './createUploadSession.js';
import { createDownloadSessionTool } from './createDownloadSession.js';
import { publishFilesTool } from './publishFiles.js';
import { appendFilesTool } from './appendFiles.js';
import { getEntryTool } from './getEntry.js';
import { updateEntryTool } from './updateEntry.js';
import { listThreadsTool } from './listThreads.js';
import { postFeedbackTool } from './postFeedback.js';
import { listEntriesTool } from './listEntries.js';
import { deleteEntryTool } from './deleteEntry.js';
import { listTeamsTool } from './listTeams.js';
import { getProfileTool } from './getProfile.js';
import { listAuditEventsTool } from './listAuditEvents.js';

/**
 * 根据部署模式返回工具集：
 * - local / remote 模式均暴露 create_entry、create_upload_session、create_download_session、append_files（remote 仅 inline UTF-8/copy_files_from）、update_entry（remote 禁止 local_path）、list_threads、post_feedback + 通用工具
 * - local 模式额外暴露本地文件工具：publish_files，且 append_files / update_entry 支持本地 paths（remote 模式绝不暴露 paths）
 */
function resolveEffectiveOAuthScopes(config: ServerConfig): string[] {
  if (config.oauthScopes && config.oauthScopes.length > 0) {
    return config.oauthScopes;
  }
  if (process.env.MCP_OAUTH_SCOPES) {
    return process.env.MCP_OAUTH_SCOPES.split(/[\s,]+/).filter(Boolean);
  }
  return ['read', 'write', 'delete', 'comment'];
}

export function createTools(client: RecteonClient, config: ServerConfig): ToolDefinition[] {
  const allowDelete = !(
    config.mode === 'remote' &&
    config.oauthEnabled === true &&
    !resolveEffectiveOAuthScopes(config).includes('delete')
  );

  const common: ToolDefinition[] = [
    createEntryTool(client, config.publicUrl),
    createUploadSessionTool(client, config.publicUrl),
    createDownloadSessionTool(client, config.publicUrl),
    appendFilesTool(client, config),
    getEntryTool(client, { recteonUrl: config.recteonUrl, publicUrl: config.publicUrl }),
    updateEntryTool(client, config),
    listThreadsTool(client, { recteonUrl: config.recteonUrl, publicUrl: config.publicUrl }),
    postFeedbackTool(client, { recteonUrl: config.recteonUrl, publicUrl: config.publicUrl }),
    listEntriesTool(client),
    ...(allowDelete ? [deleteEntryTool(client)] : []),
    listTeamsTool(client),
    listAuditEventsTool(client),
    getProfileTool(client),
  ];

  if (config.mode === 'local') {
    return [
      publishFilesTool(client, config),
      ...common,
    ];
  }
  return common;
}

export {
  createEntryTool,
  createUploadSessionTool,
  createDownloadSessionTool,
  publishFilesTool,
  appendFilesTool,
  getEntryTool,
  updateEntryTool,
  listThreadsTool,
  postFeedbackTool,
  listEntriesTool,
  deleteEntryTool,
  listTeamsTool,
  listAuditEventsTool,
  getProfileTool,
};
