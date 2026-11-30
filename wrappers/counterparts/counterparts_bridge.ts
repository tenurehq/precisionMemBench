#!/usr/bin/env bun
/**
 * Counterparts behind a line-JSON bridge, for the PrecisionMemBench wrapper (counterparts_service.py).
 *
 * Two doors, both the published npm package's own code, run in process:
 *
 *   op "tool"    a WRITE: the package's MCP server (`openServer`, what its stdio entry point composes)
 *                and `McpServer.call(tool, args)`, the tool code Claude Code reaches over stdio. One
 *                server per (user, writer session, folder), opened on first use and kept, as a
 *                session's MCP server stays up for the session.
 *   op "prompt"  a READ: the UserPromptSubmit hook, composed the way the hook's entry point
 *                (`src/adapters/claude-code/bin/hook.ts#runHook`) composes it for one event: the
 *                configuration through `hostConfig`, the folder's verdict through `hookScopeVerdict`,
 *                the session's folder through `sessionScope`, the adapter through `openAdapter`, the
 *                input through `toHookInput`, `adapter.hook("user-prompt-submit", input)`, then
 *                `deliverTurn` (which claims what the turn told). A fresh adapter per event, closed
 *                after it, as the host runs a fresh process per event. The answer is the hook's own
 *                decision record: `surfaced` (the loud tier, "Came to mind") and `footnotes` (the
 *                quiet tier, "Quietly available"), each in the hook's order.
 *
 * What runHook does that this does not, and why it does not move a decision: the plugin preamble
 * (this is not the plugin), the npm-live marker (host state beside the configuration), the twin-
 * delivery claim (one wiring here, so it always wins), the process log (lines only), and stdout.
 *
 * The event's environment is fixed here, not inherited: a person at a terminal
 * (CLAUDE_CODE_ENTRYPOINT=cli, CLAUDE_CODE_SESSION_ATTENDED=1) in the folder the request names
 * (CLAUDE_PROJECT_DIR and the payload's cwd). So a run reads the same wherever it runs.
 *
 * Per user, under <data root>/<sha256(user)[:16]>/: config.json ({dataDir, timeZone: "UTC"}),
 * scopes.json (the folder registry, never written here), store/ (the memory), folders/<name>/ (the
 * folders sessions run in).
 *
 *   COUNTERPARTS_REQUIRE_EXPLICIT_DIR=1 bun counterparts_bridge.ts <package root> <data root>
 *   stdin:  {"id": 1, "op": "tool", "user": "u", "session": "s", "folder": "f", "tool": "remember", "args": {...}}
 *           {"id": 2, "op": "prompt", "user": "u", "session": "s", "folder": "f", "prompt": "..."}
 *   stdout: {"id": 1, "ok": true, ...result, "ms": 12.3}   one per line
 *
 * The package's source runs under bun as published (TypeScript, no build step).
 */
import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";

const [pkg, rootArg] = process.argv.slice(2);
if (!pkg || !rootArg) throw new Error("usage: counterparts_bridge.ts <package root> <data root>");
const root = resolve(rootArg);
// never a person's own memory: the default store lives under the home folder
const live = resolve(homedir(), ".counterparts");
if (root === live || root.startsWith(live + sep)) throw new Error(`refusing a person's own store: ${root}`);
mkdirSync(root, { recursive: true });

const mod = (p: string) => import(pathToFileURL(join(pkg, p)).href);
const { openServer } = await mod("src/adapters/mcp/index.ts");
const { openStaticEmbedder } = await mod("src/adapters/claude-code/embed-client.ts");
const { openAdapter } = await mod("src/adapters/claude-code/index.ts");
const hook = await mod("src/adapters/claude-code/bin/hook.ts");
const { lookupScope, mostRestrictiveVerdict, scopesPath } = await mod("src/adapters/scopes.ts");
const { installRoute } = await mod("src/adapters/plugin.ts");
const { scriptArgs } = await mod("src/adapters/runtime.ts");

// The static table (npm `counterparts-model-potion`, the package's one dependency), found the way the
// package finds it. One instance, handed to every door: the hook's entry point would open the same
// table itself (`embed-client.ts#openEmbedder` -> `openStaticEmbedder()`), once per process.
const events: string[] = [];
const embedder = openStaticEmbedder({ onEvent: (n: string) => events.push(n) });
if (events.includes("embed.refused")) throw new Error(`static embedder refused: ${events.join(", ")}`);

type ToolResult = { content?: { text?: string }[]; structuredContent?: unknown; isError?: boolean };
type Server = { call(tool: string, args: Record<string, unknown>): Promise<ToolResult> };

interface UserDirs { home: string; store: string; config: string }
const users = new Map<string, UserDirs>();
function dirsFor(user: string): UserDirs {
  let u = users.get(user);
  if (u) return u;
  const home = join(root, createHash("sha256").update(user).digest("hex").slice(0, 16));
  const store = join(home, "store");
  mkdirSync(store, { recursive: true });
  const config = join(home, "config.json");
  // the zone fixed, so the day a run is dated by does not depend on the machine
  writeFileSync(config, JSON.stringify({ dataDir: store, timeZone: "UTC" }) + "\n");
  u = { home, store, config };
  users.set(user, u);
  return u;
}

/** The folder a session runs in: a real directory, so its path resolves as a host's would. */
function folderFor(u: UserDirs, name: string): string {
  if (!/^[a-z0-9][a-z0-9._-]{0,80}$/.test(name)) throw new Error(`bad folder name: ${name}`);
  const dir = join(u.home, "folders", name);
  mkdirSync(dir, { recursive: true });
  return hook.startDirectory({ cwd: dir }, {});
}

const servers = new Map<string, Server>();
function serverFor(user: string, session: string, folder: string): Server {
  const key = JSON.stringify([user, session, folder]);
  let s = servers.get(key);
  if (s) return s;
  const u = dirsFor(user);
  s = openServer({
    dir: u.store,
    session,
    scope: folderFor(u, folder),
    embedder,
    registryDir: u.store,
    scopesFile: scopesPath(u.config),
    timeZone: "UTC",
  }) as Server;
  servers.set(key, s);
  return s;
}

async function tool(req: { user: string; session: string; folder: string; tool: string; args?: Record<string, unknown> }) {
  const r = await serverFor(req.user, req.session, req.folder).call(req.tool, req.args ?? {});
  const text = (r.content ?? []).map((c) => c.text ?? "").join("");
  return { text, structured: r.structuredContent ?? null, isError: r.isError === true };
}

/** One UserPromptSubmit event, as `bin/hook.ts#runHook` runs it. */
function prompt(req: { user: string; session: string; folder: string; prompt: string }) {
  const u = dirsFor(req.user);
  const cwd = folderFor(u, req.folder);
  const env: Record<string, string> = {
    CLAUDE_PROJECT_DIR: cwd,
    CLAUDE_CODE_ENTRYPOINT: "cli",
    CLAUDE_CODE_SESSION_ATTENDED: "1",
  };
  const payload = { hook_event_name: "UserPromptSubmit", session_id: req.session, cwd, prompt: req.prompt };
  const name = "user-prompt-submit";
  const { verdict: eventVerdict, read } = hook.hookScopeVerdict(u.config, hook.eventDirectory(payload, env));
  const { config: loaded, reason } = hook.hostConfig(u.config);
  // runHook stands down on a named configuration it could not read; this one is written above
  if (reason !== "loaded") throw new Error(`configuration not read: ${reason}`);
  const scope = hook.sessionScope(loaded.dataDir, payload, env);
  const verdict = mostRestrictiveVerdict(lookupScope(read.registry, scope), eventVerdict);
  const config = verdict.mode === "observer" ? { ...loaded, observer: true } : loaded;
  const adapter = openAdapter(config, {
    command: process.execPath,
    args: scriptArgs(hook.RUNNER_PATH),
    nightArgs: scriptArgs(hook.NIGHTLY_PATH),
    configPath: u.config,
    scopeCommand: hook.hookScopeContext(u.config, env),
    install: installRoute(env),
    scope: verdict,
    ...(read.error === null ? {} : { scopeUnreadable: read.error }),
    ...(read.refused.length === 0 ? {} : { scopeRefused: read.refused.map((r: { key: string }) => r.key) }),
    embedder,
  });
  try {
    const input = hook.toHookInput(payload, {
      scope,
      env,
      ...(loaded.timeZone === undefined ? {} : { timeZone: loaded.timeZone }),
    });
    const result = adapter.hook(name, input);
    const delivery = hook.deliverTurn(name, result, payload, null, adapter, input);
    return {
      reason: result.reason,
      surfaced: [...result.surfaced],
      footnotes: [...result.footnotes],
      bytes: result.bytes,
      spawn: result.spawn ?? null,
      scope,
      verdict: verdict.mode,
      delivered: delivery.stdout.length,
    };
  } finally {
    adapter.counterpart.close();
  }
}

const out = (o: unknown) => process.stdout.write(JSON.stringify(o) + "\n");
out({ ready: true, embedder: events });
const rl = createInterface({ input: process.stdin });
for await (const line of rl) {
  if (!line.trim()) continue;
  let req: { id: unknown; op: string; [k: string]: unknown };
  try {
    req = JSON.parse(line);
  } catch (e) {
    out({ id: null, ok: false, error: `bad json: ${(e as Error).message}` });
    continue;
  }
  const t0 = performance.now();
  try {
    const r = req.op === "prompt" ? prompt(req as never) : req.op === "tool" ? await tool(req as never) : null;
    if (r === null) throw new Error(`unknown op: ${req.op}`);
    out({ id: req.id, ok: true, ...r, ms: performance.now() - t0 });
  } catch (e) {
    out({ id: req.id, ok: false, error: `${(e as Error).name}: ${(e as Error).message}`, ms: performance.now() - t0 });
  }
}
