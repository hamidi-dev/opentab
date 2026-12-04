"""Dependency-free Model Context Protocol server over stdio."""
from __future__ import annotations

import json
import sys

from opentab import __version__
from opentab.api.service import OpenTabService, ServiceError, SessionQuery
from opentab.conversations.reader import ConversationError

SERVER_NAME = "opentab"
MODERN_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
TOOLS_LIST_TTL_MS = 3_600_000

_QUERY_PROPERTIES = {
    "range": {
        "type": "string",
        "description": (
            "Inclusive root-session start-date bounds, not individual call dates. "
            "all (default), 30d, 2m, YYYY, YYYY-MM, or START..END; a single YYYY-MM-DD means since that date."
        ),
    },
    "project": {"type": "string"},
    "harness": {
        "type": "string",
        "description": "Filter loaded records; does not load another harness.",
    },
    "machine": {
        "type": "string",
        "description": "Filter loaded records; does not pull another machine.",
    },
    "model": {
        "type": "string",
        "description": "Select sessions that used this model, retaining their other models' usage.",
    },
    "search": {"type": "string"},
    "bookmarked": {"type": "boolean"},
    "include_ignored": {
        "type": "boolean",
        "description": "Bypass saved project/session ignores (default false). No ignores apply with --no-state.",
    },
    "sort": {
        "type": "string",
        "enum": ["cost", "tokens", "date", "last_activity", "title", "project"],
    },
    "reverse": {"type": "boolean"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
    "offset": {"type": "integer", "minimum": 0},
}

_CONVERSATION_SCOPE_PROPERTIES = {
    key: {**_QUERY_PROPERTIES[key], "minLength": 1, "maxLength": 4096}
    for key in ("project", "harness", "machine")
}
_CONVERSATION_SCOPE_PROPERTIES["session"] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 4096,
    "description": "session_key or unique native id",
}


def _schema(properties=None, required=None) -> dict:
    out = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


def _session_schema(extra=None, required=None) -> dict:
    props = {"session": {"type": "string", "description": "session_key or unique native id"}}
    props.update(extra or {})
    return _schema(props, ["session", *(required or [])])


TOOLS = (
    {
        "name": "opentab_usage_summary",
        "description": (
            "Summarize whole-session AI usage, including tracked subagents, from loaded records. "
            "Range and calendar groups use session start dates, not individual call dates. "
            "Returns token categories, effective scope, and accounting definitions. API-equivalent "
            "cost preserves recorded dollars and estimates only unpriced usage; it is not your bill. "
            "Saved ignores apply unless bypassed or state is disabled."
        ),
        "inputSchema": _schema(
            {
                **_QUERY_PROPERTIES,
                "limit": {
                    **_QUERY_PROPERTIES["limit"],
                    "description": "Ignored for summaries; all matching sessions and groups are included.",
                },
                "offset": {
                    **_QUERY_PROPERTIES["offset"],
                    "description": "Ignored for summaries; groups are not paginated.",
                },
                "sort": {
                    **_QUERY_PROPERTIES["sort"],
                    "description": "Groups always sort by API-equivalent cost, then tokens, descending.",
                },
                "reverse": {
                    **_QUERY_PROPERTIES["reverse"],
                    "description": "Does not change summary group order.",
                },
                "group_by": {
                    "type": "string",
                    "description": "Calendar groups use root-session start dates and include whole-session usage.",
                    "enum": [
                        "none",
                        "day",
                        "month",
                        "year",
                        "project",
                        "harness",
                        "machine",
                        "model",
                        "provider",
                    ],
                },
            }
        ),
    },
    {
        "name": "opentab_list_sessions",
        "description": "List and filter sessions. Returns qualified session_key values for detail calls.",
        "inputSchema": _schema(_QUERY_PROPERTIES),
    },
    {
        "name": "opentab_get_session",
        "description": "Get one session's totals, capabilities, note, and model usage.",
        "inputSchema": _session_schema(),
    },
    {
        "name": "opentab_get_session_nodes",
        "description": "Get one session's recursive root and subagent accounting tree.",
        "inputSchema": _session_schema(),
    },
    {
        "name": "opentab_get_session_turns",
        "description": "Get per-turn accounting. Full prompts and content keys require a server started with --allow-raw-content and an explicit request.",
        "inputSchema": _session_schema(
            {
                "include_prompts": {"type": "boolean"},
                "include_content_keys": {"type": "boolean"},
            }
        ),
    },
    {
        "name": "opentab_get_session_tools",
        "description": "Get tool and MCP-server call, token, and cost attribution for one session.",
        "inputSchema": _session_schema(),
    },
    {
        "name": "opentab_get_session_context",
        "description": "Get measured context-window growth and estimated composition for one session.",
        "inputSchema": _session_schema(),
    },
    {
        "name": "opentab_get_session_content",
        "description": "Read raw local prompt, reasoning, command, and tool output. Disabled unless the server was started with --allow-raw-content.",
        "inputSchema": _session_schema(
            {"content_key": {"type": "string"}, "confirm_raw": {"type": "boolean"}},
            ["content_key", "confirm_raw"],
        ),
    },
    {
        "name": "opentab_get_session_conversation",
        "description": (
            "Read bounded text records, not search, from one local OpenCode, Claude Code, Codex, Hermes, Copilot, pi, omp or Grok execution. "
            "The root must be in the session catalog. Default scope is root only; select a child with an exact "
            "execution_id from response.executions. Retained original occurrences, not active-branch reconstruction. "
            "Requires --allow-raw-content and confirm_raw=true. No remote reads. "
            "anchor, cursor and tail are mutually exclusive; before requires anchor."
        ),
        "inputSchema": _session_schema(
            {
                "confirm_raw": {"type": "boolean", "enum": [True]},
                "execution_id": {"type": "string", "minLength": 1},
                "anchor": {"type": "string", "minLength": 1, "maxLength": 1024},
                "cursor": {"type": "string", "minLength": 1, "maxLength": 8192},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "max_chars": {"type": "integer", "minimum": 1, "maximum": 120000, "default": 20000},
                "before": {"type": "integer", "minimum": 0, "maximum": 99, "default": 0},
                "tail": {"type": "boolean", "default": False},
            },
            ["confirm_raw"],
        ),
    },
    {
        "name": "opentab_search_conversations",
        "description": (
            "Search the existing local plaintext conversation index for bounded lexical evidence. "
            "Requires --allow-raw-content and confirm_raw=true. Saved ignores apply by default. "
            "since/until are inclusive message dates, not root-session start dates. "
            "Does not create an index, read remote text, use a network, or compute embeddings."
        ),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "inputSchema": _schema(
            {
                **_CONVERSATION_SCOPE_PROPERTIES,
                "query": {"type": "string", "minLength": 1, "maxLength": 1000},
                "confirm_raw": {"type": "boolean", "enum": [True]},
                "exclude_session": _CONVERSATION_SCOPE_PROPERTIES["session"],
                "since": {
                    "type": "string",
                    "minLength": 10,
                    "maxLength": 10,
                    "format": "date",
                    "description": "Inclusive YYYY-MM-DD message date, not root-session start date.",
                },
                "until": {
                    "type": "string",
                    "minLength": 10,
                    "maxLength": 10,
                    "format": "date",
                    "description": "Inclusive YYYY-MM-DD message date, not root-session start date.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
                "max_chars": {"type": "integer", "minimum": 1, "maximum": 120000, "default": 6000},
            },
            ["query", "confirm_raw"],
        ),
    },
    {
        "name": "opentab_index_conversations",
        "description": (
            "Explicitly create or update a persistent local plaintext index of sensitive conversation text. "
            "This writes derived raw content to OpenTab's own files; original harness records stay read-only. "
            "Requires process --allow-raw-content and confirm_index=true. Saved ignores apply by default. "
            "No network calls, remote text reads, or embeddings. Nothing is indexed automatically."
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
        "inputSchema": _schema(
            {
                **_CONVERSATION_SCOPE_PROPERTIES,
                "confirm_index": {"type": "boolean", "enum": [True]},
                "rebuild": {"type": "boolean", "default": False},
            },
            ["confirm_index"],
        ),
    },
    {
        "name": "opentab_conversation_index_status",
        "description": (
            "Read only local conversation index counts; no raw text, source discovery, service creation, "
            "index creation, or network/auth API calls. Unavailable in demo mode."
        ),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "inputSchema": _schema(),
    },
    {
        "name": "opentab_list_models",
        "description": "List models used in matching sessions or browse the bundled price catalog.",
        "inputSchema": _schema(
            {
                **_QUERY_PROPERTIES,
                "catalog": {"type": "boolean"},
                "catalog_search": {"type": "string"},
            }
        ),
    },
    {
        "name": "opentab_compare_model",
        "description": "Compare one session's actual model mix with running all its tokens at another model's list rates.",
        "inputSchema": _session_schema({"target_model": {"type": "string"}}, ["target_model"]),
    },
    {
        "name": "opentab_get_note",
        "description": "Read the authored note for one session.",
        "inputSchema": _session_schema(),
    },
    {
        "name": "opentab_set_note",
        "description": "Set an authored session note. An empty text deletes it.",
        "inputSchema": _session_schema({"text": {"type": "string", "maxLength": 500}}, ["text"]),
    },
    {
        "name": "opentab_list_preferences",
        "description": "List bookmarks, ignored sessions/projects, and pinned models.",
        "inputSchema": _schema(),
    },
    {
        "name": "opentab_update_preference",
        "description": "Add or remove a bookmark, ignored session/project, or pinned model.",
        "inputSchema": _schema(
            {
                "resource": {
                    "type": "string",
                    "enum": ["bookmark", "ignored-session", "ignored-project", "pinned-model"],
                },
                "operation": {"type": "string", "enum": ["add", "remove"]},
                "value": {"type": "string"},
            },
            ["resource", "operation", "value"],
        ),
    },
    {
        "name": "opentab_list_sources",
        "description": "List harnesses and whether their local records are present.",
        "inputSchema": _schema(),
    },
    {
        "name": "opentab_reload",
        "description": "Reload changed local harness records in this long-lived MCP process.",
        "inputSchema": _schema(),
    },
)

_TOOL_NAMES = {tool["name"] for tool in TOOLS}
_TOOL_SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in TOOLS}


class McpServer:
    def __init__(self, args, service: OpenTabService | None = None):
        self.args = args
        self._service = service

    @property
    def service(self) -> OpenTabService:
        if self._service is None:
            self._service = OpenTabService.open(
                self.args,
                allow_raw_content=bool(getattr(self.args, "allow_raw_content", False)),
            )
        return self._service

    @staticmethod
    def _error(request_id, code: int, message: str, data=None) -> dict:
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        response = {"jsonrpc": "2.0", "error": error}
        if request_id is not None:
            response["id"] = request_id
        return response

    @staticmethod
    def _success(request_id, result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _modern(request: dict) -> tuple[bool, str | None]:
        params = request.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None
        if not isinstance(meta, dict):
            return False, None
        version = meta.get("io.modelcontextprotocol/protocolVersion")
        return version is not None, version if isinstance(version, str) else None

    @staticmethod
    def _modern_result(result: dict) -> dict:
        return {
            **result,
            "resultType": "complete",
            "_meta": {
                "io.modelcontextprotocol/serverInfo": {
                    "name": SERVER_NAME,
                    "version": __version__,
                }
            },
        }

    def handle(self, request) -> dict | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "Invalid Request")
        method = request.get("method")
        is_notification = "id" not in request
        request_id = request.get("id")
        if not isinstance(method, str) or (
            not is_notification
            and (
                request_id is None
                or isinstance(request_id, bool)
                or not isinstance(request_id, (str, int))
            )
        ):
            return None if is_notification else self._error(None, -32600, "Invalid Request")
        if is_notification:
            return None
        modern, version = self._modern(request)
        if modern and version != MODERN_VERSION:
            return self._error(
                request_id,
                -32022,
                "Unsupported protocol version",
                {"supported": [MODERN_VERSION], "requested": version},
            )
        params = request.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "Invalid params")
        try:
            if method == "initialize":
                requested = params.get("protocolVersion")
                selected = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
                return self._success(
                    request_id,
                    {
                        "protocolVersion": selected,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": SERVER_NAME, "version": __version__},
                    },
                )
            if method == "server/discover" and modern:
                return self._success(
                    request_id,
                    self._modern_result(
                        {"supportedVersions": [MODERN_VERSION], "capabilities": {"tools": {}}}
                    ),
                )
            if method == "ping" and not modern:
                return self._success(request_id, {})
            if method == "tools/list":
                result = {"tools": list(TOOLS)}
                if modern:
                    # 2026-07-28 makes list results cacheable. The tool set is fixed per
                    # release and identical for every caller; raw access is gated per call.
                    result = self._modern_result(
                        {**result, "ttlMs": TOOLS_LIST_TTL_MS, "cacheScope": "public"}
                    )
                return self._success(request_id, result)
            if method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments", {})
                if (
                    not isinstance(name, str)
                    or name not in _TOOL_NAMES
                    or not isinstance(arguments, dict)
                ):
                    return self._error(request_id, -32602, "Unknown tool or invalid arguments")
                result = self.call_tool(name, arguments)
                return self._success(request_id, self._modern_result(result) if modern else result)
            return self._error(request_id, -32601, "Method not found")
        except ServiceError as exc:
            data = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
            if exc.details:
                data["error"]["details"] = exc.details
            return self._success(request_id, self._tool_result(data, is_error=True, modern=modern))
        except ConversationError as exc:
            data = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
            return self._success(request_id, self._tool_result(data, is_error=True, modern=modern))
        except (OSError, ValueError, SystemExit) as exc:
            data = {"ok": False, "error": {"code": "operation_failed", "message": str(exc)}}
            return self._success(request_id, self._tool_result(data, is_error=True, modern=modern))
        except Exception:  # noqa: BLE001 -- never leak a traceback or kill the protocol loop
            return self._error(request_id, -32603, "Internal error")

    @staticmethod
    def _tool_result(data: dict, *, is_error: bool = False, modern: bool = False) -> dict:
        result = {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(data, ensure_ascii=True, allow_nan=False),
                }
            ],
            "structuredContent": data,
            "isError": is_error,
        }
        return McpServer._modern_result(result) if modern else result

    @staticmethod
    def _query(arguments: dict) -> SessionQuery:
        fields = set(SessionQuery.__dataclass_fields__)
        unknown = set(arguments) - fields - {"group_by", "catalog", "catalog_search"}
        if unknown:
            raise ServiceError(
                "invalid_arguments", f"unknown arguments: {', '.join(sorted(unknown))}"
            )
        values = {key: value for key, value in arguments.items() if key in fields}
        try:
            return SessionQuery(**values)
        except TypeError as exc:
            raise ServiceError("invalid_arguments", str(exc)) from exc

    @staticmethod
    def _require(arguments: dict, name: str, kind=str):
        value = arguments.get(name)
        if not isinstance(value, kind) or (kind is str and not value):
            raise ServiceError("invalid_arguments", f"{name} is required")
        return value

    @staticmethod
    def _validate_arguments(name: str, arguments: dict) -> None:
        schema = _TOOL_SCHEMAS[name]
        properties = schema["properties"]
        unknown = set(arguments) - set(properties)
        if unknown:
            raise ServiceError(
                "invalid_arguments", f"unknown arguments: {', '.join(sorted(unknown))}"
            )
        missing = [key for key in schema.get("required", ()) if key not in arguments]
        if missing:
            raise ServiceError("invalid_arguments", f"missing arguments: {', '.join(missing)}")
        kinds = {"string": str, "boolean": bool, "integer": int}
        for key, value in arguments.items():
            rule = properties[key]
            kind = kinds.get(rule.get("type"))
            if kind is not None and (
                not isinstance(value, kind) or (kind is int and isinstance(value, bool))
            ):
                raise ServiceError("invalid_arguments", f"{key} must be a {rule['type']}")
            if "enum" in rule and value not in rule["enum"]:
                raise ServiceError("invalid_arguments", f"{key} has an unsupported value")
            if isinstance(value, str) and "maxLength" in rule and len(value) > rule["maxLength"]:
                raise ServiceError("invalid_arguments", f"{key} is too long")
            if isinstance(value, str) and "minLength" in rule and len(value) < rule["minLength"]:
                raise ServiceError("invalid_arguments", f"{key} must not be empty")
            if isinstance(value, int) and not isinstance(value, bool):
                if "minimum" in rule and value < rule["minimum"]:
                    raise ServiceError("invalid_arguments", f"{key} is below its minimum")
                if "maximum" in rule and value > rule["maximum"]:
                    raise ServiceError("invalid_arguments", f"{key} is above its maximum")

    def call_tool(self, name: str, arguments: dict) -> dict:
        if name not in _TOOL_SCHEMAS:
            raise ServiceError("unknown_tool", f"unknown tool: {name}")
        if name in {
            "opentab_search_conversations",
            "opentab_index_conversations",
            "opentab_conversation_index_status",
        } and getattr(self.args, "demo", False):
            raise ServiceError(
                "demo_unsupported", "conversation indexing and search are unavailable in demo mode"
            )
        if (
            name in {"opentab_get_session_conversation", "opentab_search_conversations"}
            and arguments.get("confirm_raw") is not True
        ):
            raise ServiceError("raw_content_confirmation_required", "confirm_raw must be true")
        if name == "opentab_index_conversations" and arguments.get("confirm_index") is not True:
            raise ServiceError("index_confirmation_required", "confirm_index must be true")
        self._validate_arguments(name, arguments)
        if name == "opentab_usage_summary":
            data = self.service.summary(
                self._query(arguments), group_by=str(arguments.get("group_by") or "none")
            )
        elif name == "opentab_list_sessions":
            data = self.service.list_sessions(self._query(arguments))
        elif name == "opentab_get_session":
            data = self.service.get_session(self._require(arguments, "session"))
        elif name == "opentab_get_session_nodes":
            data = self.service.session_nodes(self._require(arguments, "session"))
        elif name == "opentab_get_session_turns":
            data = self.service.session_turns(
                self._require(arguments, "session"),
                include_prompts=bool(arguments.get("include_prompts", False)),
                include_content_keys=bool(arguments.get("include_content_keys", False)),
            )
        elif name == "opentab_get_session_tools":
            data = self.service.session_tools(self._require(arguments, "session"))
        elif name == "opentab_get_session_context":
            data = self.service.session_context(self._require(arguments, "session"))
        elif name == "opentab_get_session_content":
            if arguments.get("confirm_raw") is not True:
                raise ServiceError("raw_content_confirmation_required", "confirm_raw must be true")
            data = self.service.session_content(
                self._require(arguments, "session"), self._require(arguments, "content_key")
            )
        elif name == "opentab_get_session_conversation":
            data = self.service.session_conversation(
                self._require(arguments, "session"),
                execution_id=arguments.get("execution_id"),
                anchor=arguments.get("anchor"),
                cursor=arguments.get("cursor"),
                limit=arguments.get("limit", 20),
                max_chars=arguments.get("max_chars", 20000),
                before=arguments.get("before", 0),
                tail=arguments.get("tail", False),
            )
        elif name == "opentab_search_conversations":
            data = self.service.search_conversations(
                arguments["query"],
                project=arguments.get("project"),
                harness=arguments.get("harness"),
                machine=arguments.get("machine"),
                session=arguments.get("session"),
                exclude_session=arguments.get("exclude_session"),
                since=arguments.get("since"),
                until=arguments.get("until"),
                limit=arguments.get("limit", 10),
                max_chars=arguments.get("max_chars", 6000),
            )
        elif name == "opentab_index_conversations":
            data = self.service.index_conversations(
                project=arguments.get("project"),
                harness=arguments.get("harness"),
                machine=arguments.get("machine"),
                session=arguments.get("session"),
                rebuild=arguments.get("rebuild", False),
            )
        elif name == "opentab_conversation_index_status":
            from opentab.conversations import index

            data = index.index_status()
        elif name == "opentab_list_models":
            query = self._query(arguments)
            data = self.service.list_models(
                query,
                catalog=bool(arguments.get("catalog", False)),
                search=arguments.get("catalog_search"),
                limit=query.limit,
                offset=query.offset,
            )
        elif name == "opentab_compare_model":
            data = self.service.compare_model(
                self._require(arguments, "session"), self._require(arguments, "target_model")
            )
        elif name == "opentab_get_note":
            data = self.service.get_note(self._require(arguments, "session"))
        elif name == "opentab_set_note":
            text = arguments.get("text")
            if not isinstance(text, str):
                raise ServiceError("invalid_arguments", "text must be a string")
            data = self.service.set_note(self._require(arguments, "session"), text)
        elif name == "opentab_list_preferences":
            if arguments:
                raise ServiceError("invalid_arguments", "this tool takes no arguments")
            data = self.service.list_preferences()
        elif name == "opentab_update_preference":
            data = self.service.mutate_set(
                self._require(arguments, "resource"),
                self._require(arguments, "operation"),
                self._require(arguments, "value"),
            )
        elif name == "opentab_list_sources":
            if arguments:
                raise ServiceError("invalid_arguments", "this tool takes no arguments")
            data = self.service.list_sources()
        elif name == "opentab_reload":
            if arguments:
                raise ServiceError("invalid_arguments", "this tool takes no arguments")
            self.service.reload()
            data = {"reloaded": True, "sessions": len(self.service._sessions)}
        else:
            raise ServiceError("unknown_tool", f"unknown tool: {name}")
        return self._tool_result({"ok": True, "data": data})


def run_server(args, stdin=None, stdout=None) -> int:
    server = McpServer(args)
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    # Decode one wire line at a time so bad UTF-8 cannot kill the protocol loop.
    for line in getattr(inp, "buffer", inp):
        try:
            if isinstance(line, bytes):
                line = line.decode("utf-8")
            request = json.loads(line)
        except ValueError:
            response = server._error(None, -32700, "Parse error")
        else:
            response = server.handle(request)
        if response is not None:
            out.write(
                json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
                + "\n"
            )
            out.flush()
    return 0
