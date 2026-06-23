# switchbot-agent-bridge-mcp

A tiny [MCP](https://modelcontextprotocol.io/) server for the **SwitchBot Cloud API v1.1**.

- **Zero dependencies** — pure Python standard library (`urllib`, `hmac`, …). Single file: [`server.py`](server.py).
- **stdio transport** — raw JSON-RPC over stdin/stdout. Drop it into any MCP client.
- Handles SwitchBot v1.1 request signing (HMAC-SHA256 + nonce + timestamp).

## Tools

| Tool | What it does |
|------|--------------|
| `switchbot_list_devices` | List physical devices and infrared remotes (compact: id, name, type, hub). |
| `switchbot_get_status` | Get a single device's status (`device_id`). |
| `switchbot_send_command` | Send any command: `device_id`, `command`, `parameter?` (str or object), `command_type?` (`command`/`customize`). |
| `switchbot_list_scenes` | List manual scenes configured in the SwitchBot app (`sceneId` + `sceneName`). |
| `switchbot_execute_scene` | Run a scene by `scene_id`. |

## Configuration

Credentials come **only from the environment** — nothing is stored in this repo.

| Env var | Required | Default |
|---------|----------|---------|
| `SWITCHBOT_TOKEN` | yes | — |
| `SWITCHBOT_SECRET` | yes | — |
| `SWITCHBOT_BASE_URL` | no | `https://api.switch-bot.com` |
| `SWITCHBOT_TIMEOUT` | no | `15` (seconds) |

Get your token/secret in the SwitchBot app → Profile → Preferences → Developer Options.

## Run

```bash
SWITCHBOT_TOKEN=... SWITCHBOT_SECRET=... python3 server.py
```

Then speak JSON-RPC on stdin:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"switchbot_list_devices","arguments":{}}}
```

## Use with an MCP client

```jsonc
{
  "mcpServers": {
    "switchbot": {
      "command": "python3",
      "args": ["/path/to/switchbot-agent-bridge-mcp/server.py"],
      "env": {
        "SWITCHBOT_TOKEN": "${SWITCHBOT_TOKEN}",
        "SWITCHBOT_SECRET": "${SWITCHBOT_SECRET}"
      }
    }
  }
}
```

### Deploying alongside a containerized agent (Kubernetes)

Because it's a single dependency-free file, you can mount `server.py` via a
`ConfigMap` and launch it as a stdio MCP server — no image rebuild required.
Reference the file at e.g. `/opt/mcp/switchbot/server.py` and inject the two
secrets via `secretKeyRef` (mark them `optional: true` so the pod still starts
without credentials; the server raises a clear error at call time instead).

## Notes

- **Room-specific robot-vacuum cleaning:** the device command API has no room/zone
  selection ([upstream feature request](https://github.com/OpenWonderLabs/SwitchBotAPI/issues/325)).
  The workaround is to create per-room **scenes** in the SwitchBot app (scenes can't
  be created via API) and run them with `switchbot_execute_scene`.
- **Safety:** `device_id` / `command` / `command_type` / `scene_id` are validated
  before being interpolated into request URLs; non-`100` `statusCode` responses are
  surfaced as errors.

## License

[MIT](LICENSE)
