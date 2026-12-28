# snodo serve --tunnel: managed remote tunnel via snodo.dev

## Intent
One command gives engineers a stable public HTTPS URL for their snodo MCP server, protected by OAuth and/or Cloudflare Access service-token authentication. No Cloudflare account, no DNS config, no
domain required. Requires a free snodo account (snodo-cloud provisions
the tunnel infrastructure). The core engine works without this — this
is a convenience feature for remote AI client connectivity.

## User flow

First run:
  snodo serve --tunnel [--transport streamable-http] [--port 8000]

  1. Check cloudflared is installed (which cloudflared)
     If absent: print install instructions, exit with clear error
  2. Check .snodo/tunnel.json — if exists, skip to "Subsequent runs"
  3. Check snodo account: accept an OAuth login from `snodo cloud login`
     (refreshed when near expiry) or a stored API key in
     ~/.snodo/config.yml
     If neither is present: prompt to sign up / log in:
       "snodo serve --tunnel requires a free snodo account.
        Sign up at: https://app.snodo.dev
        Then run: snodo cloud login  (or: snodo cloud connect <api_key>)"
     Exit if no account.
     The same credential authorizes tunnel provisioning and deletion. The
     `ws` transport obtains its own short-lived lease from the same login.
  4. Generate short_id: 6 random alphanumeric chars
   5. POST {cloud.tunnel_api_url}/tunnel/provision
      (tunnel worker base, default https://app.snodo.dev — NOT
       cloud.api_url, which is the audit ingest base):
       {project_slug, mode, short_id, snodo_version}
     Auth: snodo API key in Authorization header
      Response: {hostname, tunnel_token}
  6. Store in .snodo/tunnel.json:
        {hostname, tunnel_token, created_at}
  7. Start MCP server (subprocess, same as snodo serve)
  8. Start cloudflared: cloudflared tunnel run --token {tunnel_token}
  9. Wait for cloudflared to connect (parse stdout for "Registered
     tunnel connection")
   10. Only after the local MCP listener is bound AND cloudflared reports
       "Registered tunnel connection", print:

  ✓ Snodo MCP tunnel active

  Connect your MCP client through OAuth:

    URL:    https://\{hostname\}/mcp
    OAuth auth server: https://mcp-auth.snodo.dev

  Press Ctrl+C to stop.

Subsequent runs (tunnel.json exists):
  1. Start MCP server
  2. Start cloudflared with stored tunnel_token
   3. Wait for "Registered tunnel connection" before printing active. If
      registration is not confirmed within 30 seconds, stop both child process
      groups and return failure; do not print or imply that a URL is active.
      Show redacted cloudflared diagnostics and advise checking network access
      and retrying. A newly provisioned tunnel is rolled back; if rollback fails,
      retain its hostname/token and give the deliberate --delete recovery command.
      An existing tunnel is never automatically deleted on connection failure.
   4. Print:

  ✓ Snodo MCP tunnel active: https://\{hostname\}/mcp
   OAuth auth server: https://mcp-auth.snodo.dev

   Press Ctrl+C to stop.

“Tunnel active” proves that the local MCP listener bound and cloudflared
registered a connection with Cloudflare. It does not prove end-to-end client
reachability, hostname/DNS propagation, or that a client's authentication is
configured correctly.

Failed deletion recovery:
  A failed Cloud DELETE (including HTTP 500) does not establish that the
  tunnel or DNS has been removed. The CLI retains the local hostname/token
  and records local recovery metadata, but refuses to start the saved tunnel
  or claim it is active. Retry deliberately with:
    snodo serve --tunnel --delete --hostname <hostname>
  A successful HTTP 200 or no-record HTTP 404 clears the local record only
  when it names that same target. An explicit different hostname never clears
  or changes the unrelated local record. Cloud owns retry-safe resource cleanup;
  this CLI does not infer resource state from error text or blindly erase local
  credentials. Tunnel auth follows the saved auth list. OAuth uses `https://<hostname>/mcp`; service-token uses the saved Access path (normally `/mcp-st`). A service-token client sends both `CF-Access-Client-Id` and `CF-Access-Client-Secret` headers. The local server additionally verifies `Cf-Access-Jwt-Assertion`; invalid or unavailable Access keys fail closed with 401. Service-token-only tunnels appear offline to cloud dispatch and are never dispatched to; call their Access path directly. With both methods, both paths are served independently.

Ctrl+C handling:
  Stop both subprocesses (MCP server + cloudflared) cleanly

## snodo-cloud API (spec for snodo-cloud, implement separately)

POST {cloud.tunnel_api_url}/tunnel/provision   # default https://app.snodo.dev
  Auth: Bearer {snodo_api_key}
  Body: {project_slug, mode, short_id, snodo_version}
  Creates: Cloudflare tunnel + DNS record
  Returns: {hostname, tunnel_token}


## WebSocket tunnel transport

Select the outbound WebSocket relay with `snodo serve --tunnel --tunnel-transport ws`. It does not require `cloudflared`; the local MCP transport remains selected separately with `--transport`. The WebSocket transport currently supports OAuth only (no service-token authentication).

Provisioning includes the usual project slug, mode, short id, and Snodo version, plus `transport: "ws"` and the machine identity (`machine_id`). The cloud returns a hostname with the `-ws.snodo.dev` suffix (for example, `acme-api-prod-ws.snodo.dev`); unlike Cloudflare tunnel state, this transport does not require or save a tunnel token. The local `.snodo/tunnel.json` records the hostname, creation time, `transport: "ws"`, machine id, and port.

The machine opens one outbound WebSocket relay connection and announces its machine identity and available endpoint to the cloud. There is one relay owner per machine: a newly connected owner takes over from the prior connection, preventing stale processes from remaining the active endpoint. The cloud uses the announcement to route tunnel requests to that machine. On shutdown, Snodo stops the relay participant and local MCP server, releasing relay ownership; startup failures also stop the server and roll back a newly provisioned tunnel.

### Public URL alias

With `snodo serve --tunnel --tunnel-transport ws --public-url`, provisioning requests a public URL with `public_url: true`. When available, snodo cloud returns a `public_hostname` alias of the form `<random label>-pub.snodo.dev`, alongside the private hostname. Repeating a request with `public_url: true` returns the full provisioning body and keeps the active alias (or issues a new one if the old alias was released after seven idle days); a request without the flag does not remove or change an alias. The alias is stored in `.snodo/tunnel.json`. At every start with the flag, serve prints the public MCP URL and clearly announces if it differs from the last URL it printed. After seven idle days an alias may change, and the newly issued URL is announced at startup.

The relay hello lists both private and public hostnames as endpoints, each with `auth: ["oauth"]`. Relayed requests are forwarded to the child MCP server on loopback without a Host header; each request frame carries the hostname the caller used. Only the private hostname and provisioned public alias are accepted, for Host validation, token audience validation, and discovery. A bearer token must have the audience for the hostname on which it arrived. `/.well-known/oauth-protected-resource` is answered per request host as `https://<host>/mcp`. Requests with a token whose `org_id` differs from the provisioned organization are refused with HTTP 403; `sub` and owner checks are not used.

## .snodo/tunnel.json schema
{
  "hostname": "acme-api-prod-a3f7-tunnel.snodo.dev",
  "tunnel_token": "eyJ...",
  "created_at": "2026-06-07T...",
  "auth": ["oauth", "service-token"],
  "access_path": "mcp-st",
  "access_team_domain": "team.cloudflareaccess.com",
  "access_aud": "..."
}

## Acceptance criteria
- First run: provisions tunnel and starts services behind OAuth
- Subsequent runs: uses stored config, starts services
- Ctrl+C: both subprocesses stop cleanly
- cloudflared not installed: clear error with install instructions
- No snodo account: clear message with signup URL
- OAuth-only account (no API key stored): starts the tunnel
- stdio transport unchanged, no --tunnel behaviour bleeds into default

## Testing
- Unit: tunnel.json stores only tunnel hostname, token, and metadata
- Unit: cloudflared not found → clear error
- Unit: no snodo account → clear message
- Unit: OAuth-only account (no API key stored) starts the tunnel
- Unit: Ctrl+C → both processes stop
- Integration: end-to-end with real cloudflared (e2e marked test)
- Full suite passes

## Constraints
- Read cli/commands/serve_cmd.py, cli/main.py,
  infrastructure/config.py (how API key is stored/read) before
  touching anything
- OAuth bearer tokens are verified by the tunnel's MCP server
- cloudflared is a subprocess — not a Python dependency
- snodo-cloud provisioning API is a separate ticket (snodo-cloud repo)
- Touch: serve_cmd.py, cli/main.py only in snodo-public
