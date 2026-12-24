"""Benchmark container. MODE=mcp serves the documents as an MCP server; MODE=agent runs the agent.

Both mount the same ONTAP volume.
"""
import asyncio
import base64
import functools
import json
import os
import random
import socket
import statistics
import subprocess
import threading
import time
import traceback
import urllib.parse
import uuid

import anyio

from documents import Documents

DATA = os.environ.get("DATA_DIR", "/mnt/contract_docs")
REGION = os.environ.get("AWS_REGION", "us-east-1")
documents = Documents(DATA)
mount_seconds = 0.0
throttled = []  # MCP requests that AWS refused with 429 and that were sent again


def mount():
    """Returns the seconds that it took. Needs root."""
    socket.sethostname(f"bench-{uuid.uuid4().hex}")  # parallel NFS clients need different names
    os.makedirs(DATA, exist_ok=True)
    start = time.monotonic()
    for attempt in range(5):
        r = subprocess.run(["mount", "-t", "nfs", "-o", "nfsvers=4.1,proto=tcp,hard,nosuid,nodev",
                            f"{os.environ['NFS_SERVER']}:/contract_docs", DATA], capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            return round(time.monotonic() - start, 3)
        time.sleep(1 + attempt)
    raise RuntimeError(f"mount failed: {r.stderr.strip()}")


mount_lock = threading.Lock()
mounter = None  # pipes to the root process that mounts on the first request


def prepare_mount_and_drop_root():
    """AgentCore starts new sessions from a copy of a started container. A mount made at startup is copied too, and then
    hundreds of agents share one NFS connection and identity. So a small root process waits, and mounts on the first
    request, when the session is on its own. Everything else runs as uid 1000."""
    global mounter
    if os.geteuid() != 0:  # local test, or a server that has the files already
        return
    ask_read, ask_write = os.pipe()
    tell_read, tell_write = os.pipe()
    if os.fork() == 0:
        try:
            os.close(ask_write)
            if os.read(ask_read, 1):
                try:
                    answer = {"seconds": mount()}
                except Exception as e:  # noqa: BLE001 - reported to the caller
                    answer = {"error": str(e)[:300]}
                os.write(tell_write, json.dumps(answer).encode())
        finally:
            os._exit(0)
    os.close(ask_read)
    os.close(tell_write)
    mounter = (ask_write, tell_read)
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)


def ensure_mounted():
    global mounter, mount_seconds
    with mount_lock:
        if mounter:
            os.write(mounter[0], b"1")
            answer = json.loads(os.read(mounter[1], 4096) or b'{"error": "the mount process ended"}')
            if "error" in answer:
                raise RuntimeError(answer["error"])
            mounter, mount_seconds = None, answer["seconds"]


# ---------------------------------------------------------------- MCP server

def serve_mcp():
    import inspect
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.responses import JSONResponse
    server = FastMCP("contracts", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), stateless_http=True, json_response=True,
                     transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False), log_level="WARNING")

    def threaded(f):
        """Run file work in a thread, so that one server handles many agents at the same time."""
        @functools.wraps(f)
        async def wrapper(**kwargs):
            await anyio.to_thread.run_sync(ensure_mounted)
            return await anyio.to_thread.run_sync(lambda: f(**kwargs))
        wrapper.__signature__ = inspect.signature(f)
        return wrapper

    for f in (documents.list_documents, documents.search_lines, documents.search_documents, documents.fetch_document):
        server.add_tool(threaded(f), name=f.__name__, description=f.__doc__, structured_output=False)

    @server.custom_route("/ping", methods=["GET"])
    async def ping(_request):
        return JSONResponse({"status": "Healthy"})
    if os.environ.get("TLS_DIR"):
        serve_separately(server)
    else:
        server.run(transport="streamable-http")


def serve_separately(server):
    """Outside AgentCore, the server does its own encryption, checks a token and uses all processors."""
    import hmac
    import uvicorn
    from starlette.responses import PlainTextResponse
    folder, port = os.environ["TLS_DIR"], int(os.environ.get("PORT", 8443))
    with open(f"{folder}/token") as f:
        expected = f"Bearer {f.read().strip()}".encode()
    app = server.streamable_http_app()

    async def checked(scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/ping":
            shown = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(shown, expected):
                return await PlainTextResponse("a valid token is required", 401)(scope, receive, send)
        await app(scope, receive, send)

    for _ in range(int(os.environ.get("WORKERS", 1)) - 1):
        if os.fork() == 0:
            break
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)  # the kernel spreads connections over the processes
    # Send replies at once. asyncio does not do that for a socket made here, and each reply then waits for an acknowledgement.
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.bind(("0.0.0.0", port))
    config = uvicorn.Config(checked, log_level="warning", ssl_certfile=f"{folder}/cert.pem", ssl_keyfile=f"{folder}/key.pem",
                            timeout_keep_alive=120)
    uvicorn.Server(config).run(sockets=[sock])


# --------------------------------------------------------------------- Agent

PROMPT = """You help a contract manager with supplier contracts. Their portfolio is {portfolio}.
Use the tools to find the facts in the contracts. Never guess. Read no more than you need, and check every contract that could match.
A contract that ends without renewing does not renew automatically. Keep the answer short.
If you have a tool that can calculate, use it to combine facts from many contracts and to add up totals, instead of doing it yourself.

Standard wording in our contracts:
- Supplier: Example Company
- The annual fee is EUR 10,000.
- The supplier may raise the annual fee by at most 1 percent a year.
- This agreement renews automatically on 2027-05-31 for a further 12 months unless cancelled in time.
- This agreement ends on 2027-05-31 and does not renew.
- Either party may cancel by giving 30 days' written notice before the renewal or end date.
- Total liability in a contract year is limited to 100 percent of the annual fee."""
LINE_TOOLS = {"list_documents", "search_lines", "fetch_document"}
CONNECTOR_TOOLS = {"search_documents", "fetch_document"}


def make_auth():
    import boto3
    import httpx
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    credentials = boto3.Session().get_credentials()

    class Auth(httpx.Auth):
        async def async_auth_flow(self, request):
            await request.aread()
            for attempt in range(8):
                signed = AWSRequest(method=request.method, url=str(request.url), data=request.content,
                                    headers={"host": request.url.host})
                SigV4Auth(credentials.get_frozen_credentials(), "bedrock-agentcore", REGION).add_auth(signed)
                for key in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
                    if key in signed.headers:
                        request.headers[key] = signed.headers[key]
                response = yield request
                if response.status_code != 429:
                    return
                if not throttled:
                    print("first 429:", (await response.aread())[:300], flush=True)
                throttled.append(time.monotonic())
                await asyncio.sleep(random.uniform(0, min(5, 0.2 * 2 ** attempt)))
    return Auth()


remote = {}  # token and certificate of the separate MCP server


def remote_client():
    import ssl
    import boto3
    import httpx
    from langchain_mcp_adapters.client import MultiServerMCPClient
    if not remote:
        secret = boto3.client("secretsmanager", region_name=REGION).get_secret_value(SecretId=os.environ["REMOTE_TOKEN_ARN"])
        context = ssl.create_default_context(cadata=base64.b64decode(os.environ["REMOTE_CERT"]).decode())
        context.check_hostname = False  # safe here: only this one certificate is accepted, whatever the host is called
        remote.update(token=secret["SecretString"], context=context)

    def client(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(headers=headers, timeout=timeout or 60, auth=auth, verify=remote["context"], follow_redirects=False)
    return MultiServerMCPClient({"contracts": {
        "transport": "streamable_http", "url": os.environ["REMOTE_MCP_URL"], "httpx_client_factory": client,
        "headers": {"Authorization": f"Bearer {remote['token']}"}}})


def mcp_client(server_session, arm="mcp_tuned"):
    from langchain_mcp_adapters.client import MultiServerMCPClient
    if arm.startswith("mcp_remote"):
        return remote_client()
    url, auth = os.environ.get("MCP_URL"), None
    if not url:
        arn = urllib.parse.quote(os.environ["MCP_RUNTIME_ARN"], safe="")
        url, auth = f"https://bedrock-agentcore.{REGION}.amazonaws.com/runtimes/{arn}/invocations?qualifier=DEFAULT", make_auth()
    return MultiServerMCPClient({"contracts": {
        "transport": "streamable_http", "url": url, "auth": auth,
        "headers": {"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": server_session}}})


class Clock:
    """Measures time in the model and in tools, and what each returned."""

    def __init__(self):
        from langchain_core.callbacks import AsyncCallbackHandler
        clock = self
        self.model = self.tool = self.server_model = 0.0
        self.calls, self.model_calls, self.retries, self.tool_chars, self._t = [], 0, 0, 0, {}
        self._active, self._tool_start = 0, 0.0

        class Handler(AsyncCallbackHandler):
            async def on_chat_model_start(self, *_a, run_id, **_k):
                clock._t[run_id] = time.monotonic()

            async def on_llm_end(self, response, *, run_id, **_k):
                clock.model += time.monotonic() - clock._t.pop(run_id)
                clock.model_calls += 1
                meta = response.generations[0][0].message.response_metadata
                latency = meta.get("metrics", {}).get("latencyMs", 0)
                clock.server_model += (latency[0] if isinstance(latency, list) else latency) / 1000
                clock.retries += meta.get("ResponseMetadata", {}).get("RetryAttempts", 0)

            async def on_tool_start(self, serialized, _input, **_k):
                if clock._active == 0:
                    clock._tool_start = time.monotonic()
                clock._active += 1
                clock.calls.append(serialized.get("name"))

            async def on_tool_end(self, output, **_k):
                clock.tool_chars += len(str(getattr(output, "content", output)))
                self.finish()

            async def on_tool_error(self, *_a, **_k):
                self.finish()

            def finish(self):
                clock._active -= 1
                if clock._active == 0:  # parallel tool calls count once
                    clock.tool += time.monotonic() - clock._tool_start
        self.handler = Handler()


def model(model_id):
    from botocore.config import Config
    from langchain_aws import ChatBedrockConverse
    return ChatBedrockConverse(model=model_id, region_name=REGION, max_tokens=2000, temperature=0,
                               config=Config(read_timeout=120, retries={"mode": "standard", "max_attempts": 12}))


chat = {}


async def ask(p):
    from langchain.agents import create_agent
    from langchain_core.tools import StructuredTool
    arm, model_id = p["arm"], p.get("model") or os.environ["MODEL_ID"]
    chat.setdefault(model_id, None)
    chat[model_id] = chat[model_id] or model(model_id)

    async def answer(tools):
        clock, start = Clock(), time.monotonic()
        agent = create_agent(model=chat[model_id], tools=tools, system_prompt=PROMPT.format(portfolio=p["portfolio"]))
        out = await agent.ainvoke({"messages": [("user", p["text"])]},
                                  {"recursion_limit": 60, "callbacks": [clock.handler]})
        seconds = time.monotonic() - start
        ai = [m for m in out["messages"] if m.type == "ai"]
        usage = [m.usage_metadata or {} for m in ai]
        trace = [{"calls": [c["args"] for c in m.tool_calls], "in": u.get("input_tokens"), "out": u.get("output_tokens")}
                 if m.type == "ai" else {"result": m.text[:600], "characters": len(m.text)}
                 for m in out["messages"][1:] for u in [getattr(m, "usage_metadata", None) or {}]] if p.get("trace") else None
        return {"trace": trace, "answer": ai[-1].text, "seconds": round(seconds, 3), "model_seconds": round(clock.model, 3),
                "model_server_seconds": round(clock.server_model, 3), "tool_seconds": round(clock.tool, 3),
                "model_calls": clock.model_calls, "tool_calls": clock.calls, "retries": clock.retries,
                "tool_characters": clock.tool_chars, "input_tokens": sum(u.get("input_tokens", 0) for u in usage),
                "output_tokens": sum(u.get("output_tokens", 0) for u in usage)}

    def local(functions):
        def safe(f):
            @functools.wraps(f)
            def wrapper(*args, **kwargs):
                try:
                    return f(*args, **kwargs)
                except (OSError, ValueError) as e:  # give the error to the model, as the MCP server does
                    return f"ERROR: {e}"
            return wrapper
        return [StructuredTool.from_function(safe(f)) for f in functions]

    if arm == "files":
        return await answer(local(documents.line_tools() + [documents.run_command]))
    if arm == "files_same_tools":  # control: exactly the tuned MCP server's tools, without MCP
        return await answer(local(documents.line_tools()))
    from langchain_mcp_adapters.tools import load_mcp_tools
    wanted = LINE_TOOLS if arm.endswith("tuned") else CONNECTOR_TOOLS
    start = time.monotonic()
    async with mcp_client(p["server_session"], arm).session("contracts") as session:
        tools = [t for t in await load_mcp_tools(session) if t.name in wanted]
        connect = round(time.monotonic() - start, 3)
        return {**await answer(tools), "connect_seconds": connect}


async def tool_latency(p):
    """The same search without a model: only the data path."""
    args = {"portfolio": p["portfolio"], "pattern": "renews automatically on 2027-0[1-3]"}
    times = []
    if p["arm"] == "files":
        for _ in range(p.get("repeat", 5)):
            t = time.monotonic()
            await anyio.to_thread.run_sync(lambda: documents.search_lines(**args))
            times.append(time.monotonic() - t)
    else:
        async with mcp_client(p["server_session"], p["arm"]).session("contracts") as session:
            for _ in range(p.get("repeat", 5)):
                t = time.monotonic()
                r = await session.call_tool("search_lines", args)
                times.append(time.monotonic() - t)
                if r.isError:
                    raise RuntimeError(r.content[0].text)
    return {"first": round(times[0], 4), "median": round(statistics.median(times), 4), "all": [round(t, 4) for t in times]}


async def handle(p):
    await anyio.to_thread.run_sync(ensure_mounted)
    action = p["action"]
    if action == "prepare":  # start the session and load the libraries before the clock runs
        import langchain.agents, langchain_aws, langchain_mcp_adapters.client  # noqa: E401,F401
        model_id = p.get("model") or os.environ["MODEL_ID"]
        chat[model_id] = chat.get(model_id) or model(model_id)
        return {"mount_seconds": mount_seconds, "ready": os.path.ismount(DATA), "client": socket.gethostname()}
    if action == "seed":
        import corpus
        return await anyio.to_thread.run_sync(lambda: corpus.seed(DATA))
    return await {"ask": ask, "tool_latency": tool_latency}[action](p)


def serve_agent():
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def invocations(request):
        try:
            before = len(throttled)
            result = await handle(json.loads(await request.body()))
            return JSONResponse({"result": {**result, "throttled": len(throttled) - before}})
        except BaseException as e:  # noqa: BLE001 - also exception groups from the MCP client
            if isinstance(e, asyncio.CancelledError):
                raise
            while isinstance(e, BaseExceptionGroup):
                e = e.exceptions[0]
            traceback.print_exception(e)
            return JSONResponse({"error": f"{type(e).__name__}: {str(e)[:400]}"})

    async def ping(_request):
        return JSONResponse({"status": "Healthy"})
    uvicorn.run(Starlette(routes=[Route("/invocations", invocations, methods=["POST"]), Route("/ping", ping)]),
                host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), log_level="warning")


if __name__ == "__main__":
    prepare_mount_and_drop_root()
    serve_mcp() if os.environ.get("MODE") == "mcp" else serve_agent()
