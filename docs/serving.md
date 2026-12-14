# Open betayaki from another device

Betayaki has no accounts. Anyone with access can read media and prompts and change reviews. Keep the application listening on loopback. Give trusted devices access through your VPN's authenticated forwarding service or an authenticating HTTPS reverse proxy on the same machine.

## Keep the public address and path intact

For a viewer URL such as `https://review.example.test/sheet/`, edit the existing server section in your config:

```toml
[server]
host = "127.0.0.1"
port = 8095
allowed_hosts = ["review.example.test"]
base_path = "/sheet"
```

`host` selects the local interface to bind. `allowed_hosts` adds exact host names, without ports, that the proxy may forward. `base_path` prefixes the app, API, thumbnails and media routes. Leave it empty when serving at the site's root. Restart the server after changing the config.

```sh
python -m betayaki serve
```

## Example with Caddy

Point your chosen host name at the proxy and configure a TLS certificate your viewing devices trust. For a private host, the example uses Caddy's internal CA. Install its root certificate on the viewing devices. Generate a password hash interactively:

```sh
caddy hash-password
```

Give the Caddy process the resulting hash in `REVIEW_PASSWORD_HASH` and a login name in `REVIEW_LOGIN`. Replace the example host name in both configurations. This Caddyfile authenticates the site and forwards the original host and full path to betayaki.

```caddyfile
review.example.test {
    tls internal
    basic_auth {
        {env.REVIEW_LOGIN} {env.REVIEW_PASSWORD_HASH}
    }
    reverse_proxy /sheet/* 127.0.0.1:8095
}
```

Reload your proxy and open the viewer URL, including the trailing slash. Requests for the HTML, API and media all pass through the same authentication. [Caddy authentication](https://caddyserver.com/docs/caddyfile/directives/basic_auth) · [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

## Diagnose rejected requests

- **421** means the forwarded Host is outside the allowlist. The check on every route prevents a website from using its own DNS name to read the local server. Keep the browser's original Host header and add that host name to `server.allowed_hosts`.
- **403 on a change** means the browser sent an Origin whose authority differs from Host. Preserve the original host and port at the proxy. Mutations also require `Content-Type: application/json` (415 otherwise). Together these rules prevent another site's page from submitting reviews through the browser.
- **404 under a prefix** usually means the proxy stripped the prefix or `base_path` differs. Forward the requested path unchanged.

When optional translation is enabled, the worker writes one line per endpoint request to the request log or stderr. These lines contain the HTTP status or a network error and, for successful requests, unit counts. They contain no prompt text, endpoint URL, headers, response body or key.

## Library folder management

Settings can add, edit, import and remove library folders stored in the ledger. Configured folders are read-only in Settings. Removing a folder hides its assets and preserves their reviews. Add the folder again under the same name and scan it to restore the files that are present.

The default `server.manage_roots = "local"` permits folder changes and filesystem browsing when the HTTP Host is localhost, 127.0.0.1 or [::1]. A trusted reverse proxy should preserve the original Host. Rewriting remote requests to a loopback Host gives those callers local folder-management privileges. Adding a name to `allowed_hosts` accepts requests for that name but grants no folder-management privileges. Set `manage_roots = "off"` to disable management, or `"any"` to allow it for every accepted Host. On Windows the native folder chooser opens on the server desktop for loopback Hosts. Other permitted callers use the in-page folder chooser.
