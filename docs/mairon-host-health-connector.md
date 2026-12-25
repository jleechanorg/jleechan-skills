# Read-only host health connector

This change is only a local policy layer and fixture coverage. It does not serve MCP, register a connected app, implement an authorization server, expose a port, enroll a device, or issue credentials.

## Scope

An eligible, paired client may ask for the health and hostname of exactly two preconfigured hosts. Both operations take no parameters. The policy rejects any extra value, including a hostname, command, path, URL or selector. No process control, shell command, file read, arbitrary HTTP request, account change or background polling is exposed. A downstream read must return the expected hostname and echo the current per-request challenge; a failed check returns no hostname and no private diagnostic details. Use dedicated authenticated health endpoints, not general-purpose remote command endpoints.

## Deployment boundary (not implemented)

- Use a dedicated service bound only to a loopback address, with HTTPS termination at a separate reverse-proxy route. A remotely reachable endpoint is a public attack surface even if the service itself binds locally. Adding a route must not make any existing private listener public.
- Expose OAuth protected-resource metadata and use a separately managed OAuth 2.1 authorization server with PKCE. The MCP transport must cryptographically validate the issuer, token type, intended resource audience, expiration and client before constructing a `VerifiedGrant`; never construct one from a request JSON object or forwarded identity header. Enable only the `mairon.host-health.read` scope and enforce the active owner pairing on every list/call, including when the token is still valid.
- Configure hostnames, issuer, audience, allowed client and subject bindings locally. No Google credentials, bearer keys, actual addresses or private connection settings belong in source, tool descriptors, prompts or logs. Reject unknown origins and hosts at the transport. Bound request sizes and upstream times, redact diagnostics, and make revocation and rollback independently testable.
- Before adding the public route, verify locally that no client can list tools or request release of host data without a valid paired grant. Verify replays, revoked pairing, wrong audience, unrecognized tools, malformed requests, and a host mismatch fail closed. Then confirm over HTTPS that an unsigned request gets only the OAuth challenge. A paired client's two live tool receipts would prove connectivity; fixture success or access originating from an operator does not.

References: [Google's MCP developer guide](https://developers.google.com/connected-apps/mcp); [OAuth 2.1 implementation guide](https://developers.google.com/connected-apps/mcp/oauth); [MCP authorization standard](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization).
