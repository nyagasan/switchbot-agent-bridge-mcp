import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE_URL = os.environ.get("SWITCHBOT_BASE_URL", "https://api.switch-bot.com").rstrip("/")
TOKEN = os.environ.get("SWITCHBOT_TOKEN", "")
SECRET = os.environ.get("SWITCHBOT_SECRET", "")
TIMEOUT = float(os.environ.get("SWITCHBOT_TIMEOUT", "15"))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "switchbot-agent-bridge-mcp", "version": "0.1.0"}

# deviceId/command は /v1.1/devices/{id}/... に補間されるため、URL 構築前に検証して
# path traversal / delimiter injection を防ぐ。
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
COMMAND_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
COMMAND_TYPES = frozenset({"command", "customize"})
# sceneId は /v1.1/scenes/{id}/execute に補間されるため検証 (SwitchBot は UUID)。
SCENE_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

TOOLS = [
    {
        "name": "switchbot_list_devices",
        "description": (
            "List SwitchBot Cloud devices and infrared remotes. Returns compact "
            "device IDs, names, types, and hub IDs for selecting targets."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "switchbot_get_status",
        "description": "Get detailed status for a single SwitchBot device.",
        "inputSchema": {
            "type": "object",
            "required": ["device_id"],
            "properties": {
                "device_id": {
                    "type": "string",
                    "description": "SwitchBot device ID from switchbot_list_devices.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "switchbot_send_command",
        "description": (
            "Send a SwitchBot command. Common commands: turnOn, turnOff, setPosition, "
            "setMode. Use command_type='customize' for custom IR remote buttons."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["device_id", "command"],
            "properties": {
                "device_id": {
                    "type": "string",
                    "description": "SwitchBot device ID or IR remote ID.",
                },
                "command": {
                    "type": "string",
                    "description": "Command name, e.g. turnOn, turnOff, setPosition, setMode.",
                },
                "parameter": {
                    "description": (
                        "Command parameter. Defaults to 'default'. String, or an object "
                        "for commands needing structured params."
                    ),
                },
                "command_type": {
                    "type": "string",
                    "enum": ["command", "customize"],
                    "description": "'command' for normal devices, 'customize' for IR remotes.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "switchbot_list_scenes",
        "description": (
            "List manual scenes configured in the SwitchBot app. Scenes are the only "
            "way to do room-specific robot-vacuum cleaning (the device API has no room "
            "selection). Returns sceneId + sceneName; match the name the user asks for, "
            "then call switchbot_execute_scene. Scenes cannot be created via API — only "
            "in the SwitchBot app."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "switchbot_execute_scene",
        "description": (
            "Execute (run) a SwitchBot manual scene by its sceneId (from "
            "switchbot_list_scenes). E.g. run a room-cleaning scene like 'リビングを掃除'."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["scene_id"],
            "properties": {
                "scene_id": {
                    "type": "string",
                    "description": "sceneId from switchbot_list_scenes.",
                },
            },
            "additionalProperties": False,
        },
    },
]


def build_auth_headers() -> dict:
    if not TOKEN or not SECRET:
        raise RuntimeError("SWITCHBOT_TOKEN and SWITCHBOT_SECRET must be set")
    t = str(int(time.time() * 1000))
    nonce = str(uuid.uuid4())
    message = f"{TOKEN}{t}{nonce}".encode()
    sign = base64.b64encode(
        hmac.new(SECRET.encode(), message, hashlib.sha256).digest()
    ).decode("utf-8")
    return {
        "Authorization": TOKEN,
        "t": t,
        "nonce": nonce,
        "sign": sign,
        "Content-Type": "application/json",
        "charset": "utf8",
    }


def http_request(method: str, path: str, body=None) -> dict:
    url = f"{BASE_URL}{path}"
    headers = build_auth_headers()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            payload = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode() or "{}")
        except Exception:
            detail = {"error": str(e)}
        raise RuntimeError(f"switchbot {e.code}: {detail.get('message', detail)}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"switchbot unreachable: {e.reason}")
    status = payload.get("statusCode")
    if status != 100:
        raise RuntimeError(f"{payload.get('message', 'SwitchBot API error')} (statusCode: {status})")
    return payload


def summarize_devices(payload: dict) -> dict:
    body = payload.get("body", {}) or {}
    devices = [
        {
            "deviceId": d.get("deviceId", ""),
            "deviceName": d.get("deviceName", ""),
            "deviceType": d.get("deviceType", ""),
            "hubDeviceId": d.get("hubDeviceId", ""),
        }
        for d in (body.get("deviceList") or [])
        if isinstance(d, dict)
    ]
    remotes = [
        {
            "deviceId": r.get("deviceId", ""),
            "deviceName": r.get("deviceName", ""),
            "remoteType": r.get("remoteType", ""),
        }
        for r in (body.get("infraredRemoteList") or [])
        if isinstance(r, dict)
    ]
    return {
        "device_count": len(devices),
        "devices": devices,
        "infrared_remote_count": len(remotes),
        "infrared_remotes": remotes,
    }


def call_tool(name: str, args: dict) -> dict:
    if name == "switchbot_list_devices":
        return summarize_devices(http_request("GET", "/v1.1/devices"))

    if name == "switchbot_get_status":
        device_id = args.get("device_id", "")
        if not DEVICE_ID_RE.match(device_id):
            raise ValueError(f"invalid device_id: {device_id!r}")
        return http_request("GET", f"/v1.1/devices/{device_id}/status").get("body", {})

    if name == "switchbot_send_command":
        device_id = args.get("device_id", "")
        command = args.get("command", "")
        command_type = args.get("command_type", "command")
        parameter = args.get("parameter", "default")
        if not DEVICE_ID_RE.match(device_id):
            raise ValueError(f"invalid device_id: {device_id!r}")
        if not COMMAND_RE.match(command):
            raise ValueError(f"invalid command: {command!r}")
        if command_type not in COMMAND_TYPES:
            raise ValueError(f"invalid command_type: {command_type!r} (command|customize)")
        if isinstance(parameter, str):
            s = parameter.strip()
            if not s:
                parameter = "default"
            elif s[0] in "[{":
                parameter = json.loads(s)
        payload = {"command": command, "parameter": parameter, "commandType": command_type}
        return http_request(
            "POST", f"/v1.1/devices/{device_id}/commands", payload
        ).get("body", {})

    if name == "switchbot_list_scenes":
        scenes = http_request("GET", "/v1.1/scenes").get("body", []) or []
        return {
            "scene_count": len(scenes),
            "scenes": [
                {"sceneId": s.get("sceneId", ""), "sceneName": s.get("sceneName", "")}
                for s in scenes if isinstance(s, dict)
            ],
        }

    if name == "switchbot_execute_scene":
        scene_id = args.get("scene_id", "")
        if not SCENE_ID_RE.match(scene_id):
            raise ValueError(f"invalid scene_id: {scene_id!r}")
        http_request("POST", f"/v1.1/scenes/{scene_id}/execute")
        return {"executed": True, "scene_id": scene_id}

    raise ValueError(f"unknown tool: {name}")


def respond(msg_id, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> None:
    method = message.get("method")
    msg_id = message.get("id")
    if msg_id is None:
        return
    if method == "initialize":
        return respond(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "tools/list":
        return respond(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        params = message.get("params", {}) or {}
        name = params.get("name", "")
        args = params.get("arguments", {}) or {}
        try:
            result = call_tool(name, args)
            text = json.dumps(result, ensure_ascii=False, indent=2)
            return respond(msg_id, {
                "content": [{"type": "text", "text": text}],
                "isError": False,
            })
        except Exception as e:
            return respond(msg_id, {
                "content": [{"type": "text", "text": f"error: {e}"}],
                "isError": True,
            })
    if method == "ping":
        return respond(msg_id, {})
    return respond(msg_id, error={"code": -32601, "message": f"method not found: {method}"})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            handle(message)
        except Exception as e:
            sys.stderr.write(f"[mcp-switchbot] handler crashed: {e}\n")


if __name__ == "__main__":
    main()
