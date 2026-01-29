# Security Policy (memori-mcp)

This project is an MCP server that can be connected to agentic systems. Treat it as **security-sensitive**.

## Threat model (high level)

### What this server does
- Exposes two tools: `memori.remember` and `memori.recall`.
- Persists/queries memories in a local datastore (SQLite by default).

### What this server does NOT do
- No file-system reads/writes (other than the configured DB file).
- No network calls required for core operation.
- No execution of shell commands.

### Key risks & mitigations
Aligned with MCP security guidance:
- Prompt Injection (MCP-01): tools validate inputs, use size caps, and do not execute code.
- Confused Deputy (MCP-02): memories are scoped by `entity_id` + `process_id`; defaults are local and can be locked down.
- Credential exposure (MCP-04): avoid logging payloads; do not store API keys in DB.
- Insecure configuration (MCP-05): stdio transport by default; no open network listeners.
- Excessive permissions (MCP-07): minimal tool surface area.
- Data exfiltration (MCP-08): responses return only stored memory records; callers should render safely.
- DoS / resource exhaustion: input length limits and result limits.

References:
- https://modelcontextprotocol-security.io/top10/server/
- https://modelcontextprotocol-security.io/hardening/

## Reporting a vulnerability

Please do not open public issues for security problems.

Email: security@memorilabs.ai (or use GitHub Security Advisories if enabled).

Include:
- steps to reproduce
- impact assessment
- version/commit

## Hardening recommendations for deployments

- Run locally over stdio when possible (Claude Code/Cursor/Cline configs).
- If you expose over a network transport, put it behind authentication + allowlists.
- Use a dedicated DB per user/repo to prevent cross-project memory leakage.
- Monitor logs for unusual tool usage patterns.
