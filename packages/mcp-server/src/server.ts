/**
 * MCP Server with Streamable HTTP transport and OAuth/API-key auth
 */
import { readFileSync } from 'fs';
import { fileURLToPath } from 'url';
import { dirname, join } from 'path';
import cors from 'cors';
import express from 'express';
import { AsyncLocalStorage } from 'async_hooks';
import { pino } from 'pino';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from '@modelcontextprotocol/sdk/types.js';
import { mcpToolContext, type RecteonClient } from './client.js';
import { registerEntryResources } from './resources.js';
import { classifyAuthorizationHeader } from './credential.js';
import type { ServerConfig, SessionContext, ToolDefinition } from './types.js';
import { toSDKResult } from './types.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const { version } = JSON.parse(readFileSync(join(__dirname, '..', 'package.json'), 'utf-8'));

const logger = pino({
  level: process.env.LOG_LEVEL || 'info',
  transport: process.env.NODE_ENV === 'development'
    ? { target: 'pino-pretty' }
    : undefined,
});

export function createMCPServer(tools: ToolDefinition[], client?: RecteonClient): Server {
  const server = new Server(
    {
      name: 'recteon-mcp-server',
      version,
    },
    {
      capabilities: {
        tools: {},
        ...(client ? { resources: {} } : {}),
      },
    }
  );

  if (client) {
    registerEntryResources(server, client, () => sessionContext.getStore());
  }

  const defaultToolMeta = (toolName: string) => {
    if (toolName === 'delete_entry') {
      return {
        annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: false },
        securitySchemes: [{ type: 'oauth2' as const, scopes: ['delete'] }],
      };
    }
    if (toolName === 'create_entry' || toolName === 'publish_files' || toolName === 'update_entry') {
      return {
        annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
        securitySchemes: [{ type: 'oauth2' as const, scopes: ['write'] }],
      };
    }
    if (toolName === 'post_feedback') {
      return {
        annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
        securitySchemes: [{ type: 'oauth2' as const, scopes: ['comment'] }],
      };
    }
    return {
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
      securitySchemes: [{ type: 'oauth2' as const, scopes: ['read'] }],
    };
  };

  server.setRequestHandler(ListToolsRequestSchema, async () => {
    return {
      tools: tools.map((t) => {
        const defaults = defaultToolMeta(t.name);
        const annotations = t.annotations ?? defaults.annotations;
        const securitySchemes = t.securitySchemes ?? defaults.securitySchemes;
        const meta: Record<string, unknown> = {
          securitySchemes,
          ...(t._meta ?? {}),
        };
        return {
          name: t.name,
          description: t.description,
          inputSchema: t.inputSchema,
          ...(t.outputSchema ? { outputSchema: t.outputSchema } : {}),
          annotations,
          securitySchemes,
          _meta: meta,
        };
      }),
    };
  });

  server.setRequestHandler(CallToolRequestSchema, async (request, extra) => {
    const ctx = sessionContext.getStore();
    if (!ctx) {
      logger.error('No session context in CallToolRequest');
      return toSDKResult({
        content: [{ type: 'text', text: 'No session context' }],
        isError: true,
      });
    }

    const tool = tools.find((t) => t.name === request.params.name);
    if (!tool) {
      logger.warn({ tool: request.params.name }, 'Unknown tool requested');
      return toSDKResult({
        content: [{ type: 'text', text: `Unknown tool: ${request.params.name}` }],
        isError: true,
      });
    }

    try {
      const result = await mcpToolContext.run(request.params.name, () =>
        tool.handler(request.params.arguments, ctx, {
          _meta: request.params._meta ?? extra?._meta,
          sendNotification: extra?.sendNotification,
        }),
      );
      return toSDKResult(result);
    } catch (error) {
      logger.error({ tool: request.params.name, error }, 'tool execution failed');
      return toSDKResult({
        content: [{
          type: 'text',
          text: `Tool execution error: ${error instanceof Error ? error.message : 'Unknown error'}`,
        }],
        isError: true,
      });
    }
  });

  return server;
}

const sessionContext = new AsyncLocalStorage<SessionContext>();



async function authenticate(
  req: express.Request,
  client: RecteonClient,
  oauthEnabled: boolean,
): Promise<
  { ok: true; userId: number; username: string; userToken: string; credential?: SessionContext['credential'] }
  | { ok: false; status: number; error: string }
> {
  const classified = classifyAuthorizationHeader(req.headers.authorization);

  if (!oauthEnabled) {
    if (!classified || classified.kind !== 'API_KEY') {
      return { ok: false, status: 401, error: 'Only Recteon API Key (rc_live_ prefix) is supported' };
    }

    try {
      const userInfo = await client.validateToken(classified.token);
      if (!userInfo) {
        return { ok: false, status: 401, error: 'Invalid or expired API Key' };
      }
      return {
        ok: true,
        userId: userInfo.id,
        username: userInfo.username,
        userToken: classified.token,
        ...(userInfo.credential ? { credential: userInfo.credential } : {}),
      };
    } catch {
      logger.warn('Recteon unreachable during auth');
      return { ok: false, status: 503, error: 'Recteon unreachable, please try again later' };
    }
  }

  if (!classified) {
    return { ok: false, status: 401, error: 'Missing or invalid Bearer token' };
  }

  if (classified.kind === 'SESSION_JWT') {
    return { ok: false, status: 401, error: 'Session JWT is not accepted; use OAuth access token or API Key' };
  }

  try {
    if (classified.kind === 'API_KEY') {
      const userInfo = await client.validateToken(classified.token);
      if (!userInfo) {
        return { ok: false, status: 401, error: 'Invalid or expired API Key' };
      }
      return {
        ok: true,
        userId: userInfo.id,
        username: userInfo.username,
        userToken: classified.token,
        ...(userInfo.credential ? { credential: userInfo.credential } : {}),
      };
    }

    const oauthAuth = await client.authenticateOAuthToken(classified.token);
    if (!oauthAuth) {
      return { ok: false, status: 401, error: 'Invalid or expired OAuth access token' };
    }
    return {
      ok: true,
      userId: oauthAuth.id,
      username: oauthAuth.username,
      userToken: oauthAuth.downstreamToken,
    };
  } catch (e) {
    // Distinguish "this server is misconfigured" from "the backend is down":
    // reporting a missing RECTEON_API_KEY as 503 would send operators chasing
    // an outage that does not exist.
    const message = e instanceof Error ? e.message : String(e);
    if (/RECTEON_API_KEY/.test(message)) {
      logger.error({ err: message }, 'MCP OAuth misconfigured: missing introspection key');
      return { ok: false, status: 500, error: `MCP OAuth misconfigured: ${message}` };
    }
    logger.warn('Recteon unreachable during auth');
    return { ok: false, status: 503, error: 'Recteon unreachable, please try again later' };
  }
}

function normalizeOrigin(value: string): string | null {
  try {
    const parsed = new URL(value.trim());
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    return parsed.origin.toLowerCase();
  } catch {
    return null;
  }
}

function isLoopbackOrigin(origin: string): boolean {
  try {
    const parsed = new URL(origin);
    const host = parsed.hostname.toLowerCase();
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
  } catch {
    return false;
  }
}

function isValidOrigin(origin: string | undefined, allowedOrigins: string[]): boolean {
  if (!origin) return true;
  const normalized = normalizeOrigin(origin);
  if (!normalized) return false;
  if (isLoopbackOrigin(normalized)) return true;

  // DNS rebinding protection: require exact origin match against explicit allowlist (no wildcard, no prefix match)
  return allowedOrigins.some((allowed) => {
    const trimmed = allowed.trim();
    if (!trimmed || trimmed === '*') return false;
    const normalizedAllowed = normalizeOrigin(trimmed);
    return normalizedAllowed !== null && normalized === normalizedAllowed;
  });
}

export function createExpressApp(
  tools: ToolDefinition[],
  config: ServerConfig,
  client: RecteonClient
): express.Application {
  const app = express();
  const oauthEnabled = config.oauthEnabled === true;

  const corsOrigins = process.env.MCP_CORS_ORIGINS?.split(',') || config.corsOrigins;
  app.use(cors({
    origin: corsOrigins,
    methods: ['GET', 'POST', 'DELETE'],
    allowedHeaders: ['Authorization', 'Content-Type', 'mcp-session-id', 'MCP-Protocol-Version', 'X-Recteon-Namespace'],
    exposedHeaders: ['mcp-session-id', 'WWW-Authenticate'],
  }));

  // contract: G12-C3
  const jsonBodyLimit =
    (config.jsonBodyLimit ?? process.env.MCP_JSON_BODY_LIMIT ?? '10mb').trim() || '10mb';
  const parseMcpJson = express.json({ limit: jsonBodyLimit });

  app.use((req, res, next) => {
    logger.info({ method: req.method, path: req.path }, 'request');
    next();
  });

  if (oauthEnabled) {
    const buildPrmPayload = () => {
      const resourceBase = (config.mcpPublicUrl || config.publicUrl || config.recteonUrl).replace(/\/$/, '');
      const authServer = (config.oauthIssuerUrl || config.recteonUrl).replace(/\/$/, '');
      return {
        resource: `${resourceBase}/mcp`,
        authorization_servers: [authServer],
        bearer_methods_supported: ['header'],
        scopes_supported: config.oauthScopes && config.oauthScopes.length > 0
          ? config.oauthScopes
          : (process.env.MCP_OAUTH_SCOPES
            ? process.env.MCP_OAUTH_SCOPES.split(/[\s,]+/).filter(Boolean)
            : ['read', 'write', 'delete', 'comment']),
      };
    };
    app.get('/.well-known/oauth-protected-resource', (_req, res) => {
      res.json(buildPrmPayload());
    });
    app.get('/.well-known/oauth-protected-resource/mcp', (_req, res) => {
      res.json(buildPrmPayload());
    });
  }

  app.post('/mcp', async (req, res) => {
    // 1. Origin check (DNS rebinding protection) BEFORE reading body
    const origin = req.headers.origin;
    if (!isValidOrigin(origin, corsOrigins)) {
      res.status(403).json({ error: 'Invalid Origin header' });
      return;
    }

    // 2. Stateless authentication BEFORE reading/parsing body (prevents unauthenticated 413 oracle / DoS)
    const auth = await authenticate(req, client, oauthEnabled);
    if (!auth.ok) {
      if (oauthEnabled && auth.status === 401) {
        const resourceBase = (config.mcpPublicUrl || config.publicUrl || config.recteonUrl).replace(/\/$/, '');
        const hasAuthHeader = Boolean(req.headers.authorization?.trim());
        const challenge = hasAuthHeader
          ? `Bearer resource_metadata="${resourceBase}/.well-known/oauth-protected-resource", error="invalid_token"`
          : `Bearer resource_metadata="${resourceBase}/.well-known/oauth-protected-resource"`;
        res.setHeader('WWW-Authenticate', challenge);
      }
      res.status(auth.status).json({ error: auth.error });
      return;
    }

    // 3. Parse JSON body ONLY after Origin + authentication succeed
    try {
      await new Promise<void>((resolve, reject) => {
        parseMcpJson(req, res, (err: unknown) => {
          if (err) {
            reject(err);
          } else {
            resolve();
          }
        });
      });
    } catch (err: unknown) {
      const e = err as { type?: string; status?: number; statusCode?: number };
      if (e?.type === 'entity.too.large' || e?.status === 413 || e?.statusCode === 413) {
        res.status(413).json({
          error: {
            code: 'PAYLOAD_TOO_LARGE',
            message: `Request body exceeds configured MCP_JSON_BODY_LIMIT (${jsonBodyLimit})`,
            details: { limit: jsonBodyLimit },
          },
        });
        return;
      }
      if (
        e?.type === 'entity.parse.failed' ||
        err instanceof SyntaxError ||
        e?.status === 400 ||
        e?.statusCode === 400
      ) {
        res.status(400).json({
          error: {
            code: 'INVALID_JSON',
            message: 'Invalid JSON request body',
          },
        });
        return;
      }
      logger.error({ err: err instanceof Error ? err.message : String(err) }, 'failed to parse MCP JSON body');
      res.status(500).json({
        error: {
          code: 'INTERNAL_ERROR',
          message: 'Failed to parse request body',
        },
      });
      return;
    }

    const rawNamespace = req.headers['x-recteon-namespace'] as string | undefined;
    const namespace = rawNamespace?.trim() || undefined;

    if (namespace && !config.pathNamespaces[namespace]) {
      res.status(400).json({
        error: `Unknown path namespace: "${namespace}". Configured namespaces: ${Object.keys(config.pathNamespaces).join(', ') || '(none)'}`,
      });
      return;
    }

    const ctx: SessionContext = {
      userToken: auth.userToken,
      userId: auth.userId,
      username: auth.username,
      ...(auth.credential ? { credential: auth.credential } : {}),
      namespace,
      pathNamespaces: config.pathNamespaces,
    };

    // Create a fresh transport per request — no session ID assigned
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });

    const server = createMCPServer(tools, client);
    await server.connect(transport);

    await sessionContext.run(ctx, () =>
      transport.handleRequest(req, res, req.body)
    );

    // Explicit cleanup (transport is ephemeral in stateless mode)
    try { await transport.close(); } catch { /* already closed */ }
  });

  // GET /mcp — Server-initiated notifications not supported
  // This endpoint is intentionally not implemented; all requests use POST /mcp with enableJsonResponse
  app.get('/mcp', async (_req, res) => {
    res.status(405).json({ error: 'Server-initiated notifications not supported. Use POST /mcp for all client requests.' });
  });

  // DELETE /mcp — stateless: no session to terminate, acknowledge gracefully
  app.delete('/mcp', async (_req, res) => {
    res.status(200).json({ ok: true });
  });

  // llms.txt redirect to GitHub raw (for remote Agent discovery)
  app.get('/llms.txt', async (_req, res) => {
    res.redirect('https://github.com/randomgitsrc/recteon/blob/main/packages/mcp-server/llms.txt?raw=true');
  });

  // Health check
  app.get('/health', async (_req, res) => {
    const isRecteonHealthy = await client.ping();

    const healthResponse: {
      status: string;
      version: string;
      recteon: string;
      config: {
        source: string;
        path: string | null;
        recteon_url: string;
        public_url: string;
        api_key_configured: boolean;
        cwd: string;
        mode: string;
        allowed_paths: string[];
      };
      recteon_error?: string;
    } = {
      status: isRecteonHealthy ? 'ok' : 'degraded',
      version,
      recteon: isRecteonHealthy ? 'ok' : 'unreachable',
      config: {
        source: config.configSource,
        path: config.configPath,
        recteon_url: config.recteonUrl || '',
        public_url: config.publicUrl || '',
        api_key_configured: !!config.apiKey,
        cwd: process.cwd(),
        mode: config.mode,
        allowed_paths: config.mode === 'local' ? config.allowedPaths : [],
      }
    };

    if (!isRecteonHealthy) {
      healthResponse.recteon_error = `Failed to connect to Recteon at ${config.recteonUrl}`;
      res.status(503).json(healthResponse);
      return;
    }

    res.json(healthResponse);
  });

  // Final structured JSON error handler (never emit Express HTML stack traces)
  app.use((err: unknown, _req: express.Request, res: express.Response, next: express.NextFunction) => {
    if (res.headersSent) {
      next(err);
      return;
    }
    const e = err as { type?: string; status?: number; statusCode?: number; message?: string };
    if (e?.type === 'entity.too.large' || e?.status === 413 || e?.statusCode === 413) {
      res.status(413).json({
        error: {
          code: 'PAYLOAD_TOO_LARGE',
          message: `Request body exceeds configured MCP_JSON_BODY_LIMIT (${jsonBodyLimit})`,
          details: { limit: jsonBodyLimit },
        },
      });
      return;
    }
    if (
      e?.type === 'entity.parse.failed' ||
      err instanceof SyntaxError ||
      e?.status === 400 ||
      e?.statusCode === 400
    ) {
      res.status(400).json({
        error: {
          code: 'INVALID_JSON',
          message: 'Invalid JSON request body',
        },
      });
      return;
    }
    logger.error({ err: e?.message || String(err) }, 'unhandled server error');
    res.status(500).json({
      error: {
        code: 'INTERNAL_ERROR',
        message: 'Internal server error',
      },
    });
  });

  return app;
}

export { sessionContext, logger };
