import { RecteonApiError } from '../types.js';
import type { ToolResult } from '../types.js';

export function translateError(error: unknown, action: string): ToolResult {
  if (error instanceof RecteonApiError) {
    let message: string;
    if (error.status === 401) {
      message = '认证失败：API Key 无效或已过期，请检查配置';
    } else if (error.status === 403) {
      message = '权限不足';
    } else {
      message = `操作失败：${error.message}`;
    }
    return {
      content: [{ type: 'text', text: `✗ ${message}` }],
      isError: true,
    };
  }
  return {
    content: [{
      type: 'text',
      text: `✗ Failed to ${action}: ${error instanceof Error ? error.message : 'Unknown error'}`,
    }],
    isError: true,
  };
}

export function formatOriginLabel(
  actor: {
    display_label?: string | null;
    agent_key?: string | null;
    client_type?: string | null;
    auth_type?: string | null;
  } | null | undefined,
): string {
  if (!actor) return 'Legacy / Unknown';
  const label = actor.display_label?.trim();
  const agentKey = actor.agent_key?.trim();
  const clientType = actor.client_type?.trim();
  const authType = actor.auth_type?.trim();

  if (label && agentKey && label !== agentKey) {
    return `${label} (${agentKey})`;
  }
  if (label) return label;
  if (agentKey) return agentKey;
  if (clientType) return clientType;
  if (authType) return authType;
  return 'Legacy / Unknown';
}