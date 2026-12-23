import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { formatOriginLabel, translateError } from './utils.js';
import { shouldHaveExtension, suggestFileExtension, isSpecialFilename } from './fileNaming.js';

const schema = z.object({
  summary: z.string().min(1),
  files: z.array(z.object({
    filename: z.string().min(1),
    content: z.string(),
    path: z.string().optional(),
    is_primary: z.boolean().optional(),
  })).min(1),
  slug: z.string().optional(),
  tags: z.array(z.string()).optional(),
  is_public: z.boolean().optional(),
  expires_in: z.string().optional(),
  idempotency_key: z.string().optional(),
  team_id: z.string().optional(),
  primary_path: z.string().min(1).optional(),
  client_ref: z.string().min(1).max(128).optional(),
});

export const createEntryTool = (client: RecteonClient, publicUrl: string): ToolDefinition => ({
  name: 'create_entry',
  description: `Create a new Recteon entry with files. Returns the entry URL.

Best practices for filenames:
- Markdown documents: use .md extension (e.g., "readme.md", "guide.md")
- HTML pages: use .html extension (e.g., "index.html", "demo.html")
- Code files: use appropriate extension (e.g., ".py", ".js", ".ts", ".go")
- Config files: use .json, .yaml, .toml as appropriate
- Special files can omit extension: .env, Makefile, Dockerfile, README

The tool will suggest appropriate extensions if missing.

Examples:
- Create Markdown doc: {"summary": "API Guide", "files": [{"filename": "api-guide.md", "content": "# API..."}]}
- Create HTML demo: {"summary": "Chart Demo", "files": [{"filename": "index.html", "content": "<!DOCTYPE html>..."}, {"filename": "style.css", "content": "..."}]}
- Create code snippet: {"summary": "Fix for bug #123", "files": [{"filename": "fix.py", "content": "def fix():..."}]}
- Create private entry: {"summary": "Internal notes", "files": [...], "is_public": false}
- Multi-file with paths: {"summary": "Project", "files": [{"filename": "main.py", "path": "src", "content": "..."}, {"filename": "README.md", "content": "..."}]}
- With expiration: {"summary": "Temp report", "files": [...], "expires_in": "7d"}
- No expiration: {"summary": "Permanent", "files": [...], "expires_in": "0"}

Default: If expires_in is omitted, the server's default expiration applies. Check /api/v1/config/limits for current setting.

TEAM VISIBILITY:
- To publish to a team (visible to team members only):
  1. Call list_teams to see your teams
  2. Pass team_id from the result, e.g. {"team_id": "proj-a"}
- IMPORTANT: if you omit team_id and is_public, the server applies your connected credential's default_team_id/default_visibility policy (default: PUBLIC only if no credential policy is set).`,
  inputSchema: {
    type: 'object',
    properties: {
      summary: { type: 'string', description: 'Entry summary/description' },
      files: {
        type: 'array',
        description: 'Files to include. Markdown/HTML/Code files should have extensions (.md, .html, .py, etc.) for proper rendering',
        items: {
          type: 'object',
          properties: {
            filename: {
              type: 'string',
              description: 'Filename (e.g., "readme.md", "index.html", "main.py", ".env", "Makefile")'
            },
            content: { type: 'string' },
            path: {
              type: 'string',
              description: 'Optional subdirectory path (e.g., "src", "docs") for organizing multi-file entries'
            },
            is_primary: {
              type: 'boolean',
              description: 'Optional flag marking this file as the primary default file for the entry'
            },
          },
          required: ['filename', 'content'],
        },
      },
      slug: { type: 'string', description: 'Custom URL slug (auto-generated if not provided)' },
      tags: { type: 'array', items: { type: 'string' } },
      is_public: { type: 'boolean', description: 'Whether entry is public. Omit to follow your connected credential default_visibility policy (default: PUBLIC only if unset).' },
      team_id: { type: 'string', description: 'Team slug to publish to (visible to team members only). Omit to follow your credential default_team_id / default_visibility policy (or is_public if explicitly set). Call list_teams to see your teams first.' },
      expires_in: { type: 'string', description: 'Expiration duration (e.g., "7d", "1h"). Default: configured on server. Use "0" for no expiration.' },
      idempotency_key: { type: 'string', description: 'Idempotency key for safe retries. Same key returns existing entry.' },
      primary_path: { type: 'string', description: 'Optional relative path or filename of the primary file to display by default in multi-file entries' },
      client_ref: { type: 'string', description: 'Optional unverified caller session/run reference stored in declared_context (never overrides server-derived origin).' },
    },
    required: ['summary', 'files'],
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);

      // Check for files that might benefit from having extensions
      const suggestions: string[] = [];
      for (const file of params.files) {
        if (shouldHaveExtension(file.filename)) {
          const ext = suggestFileExtension(file.filename, file.content);
          if (ext) {
            suggestions.push(`  - "${file.filename}" → "${file.filename}${ext}"`);
          }
        }
      }

      // Create the entry
      const entry = await client.createEntry({
        summary: params.summary,
        files: params.files,
        slug: params.slug,
        tags: params.tags,
        is_public: params.is_public,
        expires_in: params.expires_in,
        idempotency_key: params.idempotency_key,
        team_id: params.team_id,
        ...(params.primary_path !== undefined ? { primary_path: params.primary_path } : {}),
        ...(params.client_ref !== undefined ? { client_ref: params.client_ref } : {}),
      }, ctx.userToken);

      // Build response with optional suggestions
      const resolvedTitle =
        (typeof entry.summary === 'string' && entry.summary.trim().length > 0
          ? entry.summary.trim()
          : undefined) ??
        (params.summary.trim().length > 0 ? params.summary.trim() : undefined);
      const titleLine = resolvedTitle ? `Title: ${resolvedTitle}\n` : '';
      const effectiveTeam = entry.team_id ?? params.team_id;
      const teamLine = effectiveTeam ? `\nTeam: ${effectiveTeam}` : '';
      const createdByLine = entry.origin?.created_by
        ? `\nCreated By: ${formatOriginLabel(entry.origin.created_by)}`
        : '';
      let responseText = `✓ Entry created successfully

${titleLine}URL: ${publicUrl}/${entry.slug}
Slug: ${entry.slug}
Files: ${entry.files.length}
Visibility: ${entry.is_public ? 'public' : 'private'}${teamLine}${createdByLine}
Created: ${entry.created_at}`;

      if (entry.expires_at) {
        const expiresDate = new Date(entry.expires_at);
        responseText += `\nExpires: ${expiresDate.toISOString().slice(0, 10)}`;
      } else {
        responseText += `\nExpires: never`;
      }

      if (suggestions.length > 0) {
        responseText += `\n\n💡 Tip: Consider adding extensions for better rendering:\n${suggestions.join('\n')}`;
      }

      return {
        content: [{
          type: 'text',
          text: responseText,
        }],
      };
    } catch (error) {
      return translateError(error, 'create entry');
    }
  },
});