import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { formatOriginLabel, translateError } from './utils.js';
import { shouldHaveExtension, suggestFileExtension, isSpecialFilename } from './fileNaming.js';

function normalizeCreateFile(file: {
  filename: string;
  content: string;
  path?: string;
  is_primary?: boolean;
}) {
  const cleanSegments = (raw: string): string[] =>
    raw
      .trim()
      .replace(/\\/g, '/')
      .split('/')
      .filter((seg) => seg !== '' && seg !== '.');

  const fSegs = cleanSegments(file.filename);
  const pSegs = file.path ? cleanSegments(file.path) : [];

  // Preserve '..' segments untouched so backend security validation rejects traversal explicitly.
  if (fSegs.includes('..') || pSegs.includes('..')) {
    return file;
  }

  if (fSegs.length === 0) {
    return file;
  }

  const canonicalFilename = fSegs[fSegs.length - 1];
  let canonicalPath: string | undefined;

  if (pSegs.length === 0) {
    canonicalPath = fSegs.length > 1 ? fSegs.join('/') : undefined;
  } else if (
    pSegs.length >= fSegs.length &&
    fSegs.every((seg, idx) => pSegs[pSegs.length - fSegs.length + idx] === seg)
  ) {
    // Caller already supplied full relative path (e.g. path="probe/alpha.txt", filename="alpha.txt")
    canonicalPath = pSegs.join('/');
  } else {
    // Caller supplied subdirectory path (e.g. path="probe", filename="alpha.txt")
    canonicalPath = [...pSegs, ...fSegs].join('/');
  }

  return {
    ...file,
    filename: canonicalFilename,
    ...(canonicalPath !== undefined ? { path: canonicalPath } : { path: undefined }),
  };
}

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
  team_ids: z.array(z.string().min(1)).optional(),
  primary_path: z.string().min(1).optional(),
  client_ref: z.string().min(1).max(128).optional(),
});

// contract: G12-C4
export const createEntryTool = (client: RecteonClient, publicUrl: string): ToolDefinition => ({
  name: 'create_entry',
  description: `Create a new Recteon entry with files. Returns the entry URL.

HONEST DELIVERY CONTRACT (STRICT):
- Remote \`create_entry\` accepts UTF-8 text files ONLY. It cannot upload binary assets (PNG, JPG, PDF, design mockups, screenshots, videos, archives, etc.).
- When any requested binary asset cannot be uploaded via \`create_entry\`, you MUST explicitly report each missing binary asset to the user AND provide the fallback upload URL: \`${publicUrl}/<slug>?action=upload\`.
- It is STRICTLY FORBIDDEN to fabricate stand-in/fake/placeholder images or low-fidelity HTML/SVG replacements and claim delivery is complete.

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
  2. Pass team_ids (preferred, supports 1 or more teams) or legacy team_id, e.g. {"team_ids": ["proj-a", "proj-b"]}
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
              description: 'Optional subdirectory (e.g., "src", "docs") or full relative path (e.g., "src/main.py"). Subdirectories are normalized with filename into a unique full relative path; duplicate full paths within an entry are rejected.'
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
      team_id: { type: 'string', description: 'Legacy single team slug alias (prefer team_ids). Omit to follow your credential default_team_id / default_visibility policy (or is_public if explicitly set). Call list_teams to see your teams first.' },
      team_ids: { type: 'array', items: { type: 'string' }, description: 'List of team slugs to publish to (read-only visible to members of all specified teams; mutually exclusive with is_public=true). Omit to follow credential defaults.' },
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

      // Normalize (filename, path) so subdirectory paths never collide on backend storage
      const normalizedFiles = params.files.map(normalizeCreateFile);

      // Create the entry
      const entry = await client.createEntry({
        summary: params.summary,
        files: normalizedFiles,
        slug: params.slug,
        tags: params.tags,
        is_public: params.is_public,
        expires_in: params.expires_in,
        idempotency_key: params.idempotency_key,
        team_id: params.team_id,
        ...(params.team_ids !== undefined ? { team_ids: params.team_ids } : {}),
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
      const teamSlugs = entry.teams?.length
        ? entry.teams.map((t) => t.slug)
        : (params.team_ids?.length ? params.team_ids : []);
      const effectiveTeam = entry.team_id ?? entry.team?.slug ?? params.team_id;
      const teamLine = teamSlugs.length > 0
        ? `\nTeams: ${teamSlugs.join(', ')}`
        : (effectiveTeam ? `\nTeam: ${effectiveTeam}` : '');
      const createdByLine = entry.origin?.created_by
        ? `\nCreated By: ${formatOriginLabel(entry.origin.created_by)}`
        : '';
      const primaryLine = params.primary_path ? `\nPrimary: ${params.primary_path}` : '';
      let responseText = `✓ Entry created successfully

${titleLine}URL: ${publicUrl}/${entry.slug}
Raw URL: ${publicUrl}/api/v1/entries/${entry.slug}/raw
ZIP Download: ${publicUrl}/api/v1/entries/${entry.slug}/download
Add Files URL: ${publicUrl}/${entry.slug}?action=upload
Slug: ${entry.slug}
Files: ${entry.files.length}${primaryLine}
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