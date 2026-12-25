"""Sign in with ChatGPT for DeskPilot. Network endpoints are fixed, never profile supplied."""
import base64
import contextlib
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid
import webbrowser

AUTH = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
USAGE = "https://chatgpt.com/settings/usage"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
ROOT = Path(os.getenv("LOCALAPPDATA") or (Path.home()/".local"/"share"))/"DeskPilot-SignIn"
LOCK = threading.RLock()
LOGIN = threading.Lock()
PLAN = "https://chatgpt-plan.invalid/v1/"
LIMIT = "Plan use is paused in DeskPilot. Open Settings > Models > Enable ChatGPT plan after checking your limits. No API fallback."
DENIED = "ChatGPT denied plan access. Check account permissions in Settings > Models. No API fallback."
SIGN_IN = "Continue with ChatGPT and allow plan use in Settings > Connections."
REACHED = "ChatGPT reported an app or plan usage limit. Requests paused. Check Manage usage in Settings > Models."
last_limit_notice = 0
# Why plan use is off. These are DeskPilot's own words: they go to the chat, Settings and the log.
WHY = {"user": "you paused it in Settings", "new": "a new sign-in starts paused",
       "session": "ChatGPT ended the session", "renewal": "ChatGPT refused to renew the sign-in",
       "limit": "ChatGPT reported a usage limit", "denied": "ChatGPT denied plan access", "eligible": "ChatGPT said this account or workspace is not eligible"}


class PlanError(RuntimeError):
    pass


class StreamInterrupted(PlanError):
    """No validated completion. The caller can retry the current generation."""


EARLY_END = "ChatGPT stream ended before completion. No actions accepted."


class PlanRequestRejected(PlanError):
    """A request validation failure, distinct from access errors or a plan limit."""


class SessionExpired(PlanError):
    pass


class PlanUnavailable(PlanError):
    """The service is down or busy. Nothing was refused, so the same request can be retried."""


def is_plan(url):
    return str(url or "").strip().lower().startswith(PLAN[:-1])


def _record_id(url):
    value = url.rstrip("/").removeprefix(PLAN)
    if not re.fullmatch("[a-f0-9]{32}", value):
        raise PlanError("Invalid ChatGPT connection. Reconnect in Settings.")
    return value


def _protected(data, decrypt):
    if sys.platform == "win32":
        import ctypes as ct
        class Blob(ct.Structure):
            _fields_ = [("size", ct.c_uint32), ("ptr", ct.c_void_p)]
        buf = ct.create_string_buffer(data)
        src, dst = Blob(len(data), ct.addressof(buf)), Blob()
        fn = ct.windll.crypt32.CryptUnprotectData if decrypt else ct.windll.crypt32.CryptProtectData
        if not fn(ct.byref(src), None, None, None, None, 1, ct.byref(dst)):
            raise PlanError("Windows could not unlock DeskPilot sign-in storage.")
        try:
            return ct.string_at(dst.ptr, dst.size)
        finally:
            ct.windll.kernel32.LocalFree(ct.c_void_p(dst.ptr))
    # Secret Service stores a small random encryption key, never tokens on the command line.
    from cryptography.fernet import Fernet
    attrs = ["application", "DeskPilot", "service", "chatgpt-plan-v1"]
    def run(args, payload=None):
        return subprocess.run(["/usr/bin/secret-tool", *args, *attrs], input=payload,
                              capture_output=True, timeout=30)
    try:
        key = run(["lookup"]).stdout.strip()
        if not key and not decrypt and not (ROOT/"accounts.bin").exists():
            key = Fernet.generate_key()
            if run(["store", "--label=DeskPilot ChatGPT"], key).returncode or run(["lookup"]).stdout.strip()!=key:
                raise ValueError()
        cipher = Fernet(key)
        return cipher.decrypt(data) if decrypt else cipher.encrypt(data)
    except Exception:
        raise PlanError("Unlock Secret Service and install secret-tool (libsecret) for ChatGPT sign-in.") from None


def _save(data):
    """Write the registrations atomically. Call only while holding the vault lock."""
    raw = _protected(json.dumps(data).encode(), False)
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, ROOT/"accounts.bin")


@contextlib.contextmanager
def _vault(wait=True):
    # Both the desktop and its separate Settings process can refresh this registration. That takes as
    # long as the network does. Without `wait` it is an error when somebody else is at it.
    if not LOCK.acquire(wait):
        raise BlockingIOError("The sign-in store is in use.")
    try:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (ROOT/"session.lock").open("a+b") as f:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            path = ROOT/"accounts.bin"
            data = (json.loads(_protected(path.read_bytes(), True)) if path.exists()
                    else {"host": "urn:uuid:"+str(uuid.uuid4()), "accounts": {}})
            previous = json.dumps(data) if path.exists() else ""
            try:
                yield data
            finally:
                if previous != json.dumps(data):
                    _save(data)
    finally:
        LOCK.release()


def _http():
    import httpx
    return httpx.Client(timeout=25, follow_redirects=False, trust_env=False)


def _trusted(url):
    if not isinstance(url, str) or not url.startswith(AUTH+"/"):
        raise PlanError("Unexpected OpenAI discovery URL.")
    return url


def _discover(http):
    doc = http.get(AUTH+"/.well-known/openid-configuration").raise_for_status().json()
    if doc.get("issuer") != AUTH:
        raise PlanError("Invalid OpenAI issuer.")
    return doc


def _identity(http, token, client, nonce):
    try:
        import jwt
        if not jwt.algorithms.has_crypto or not hasattr(jwt, "PyJWK"):
            raise ImportError
    except (ImportError, AttributeError):
        raise PlanError("ChatGPT identity verification is unavailable. Repair DeskPilot or install "
                        "PyJWT[crypto] from requirements.txt when running from source.") from None
    keys = http.get(_trusted(_discover(http)["jwks_uri"])).raise_for_status().json()["keys"]
    kid = jwt.get_unverified_header(token)["kid"]
    key = next(k for k in keys if k.get("kid")==kid and k.get("use","sig")=="sig"
               and k.get("kty")=="RSA" and k.get("alg","RS256")=="RS256")
    claims = jwt.decode(token, jwt.PyJWK.from_dict(key).key, algorithms=["RS256"],
                        audience=client, issuer=AUTH, options={"require":["sub","iat","exp"]})
    if ((nonce and not secrets.compare_digest(claims.get("nonce",""),nonce))
            or claims.get("azp",client)!=client or not claims["sub"]):
        raise PlanError("ChatGPT identity check failed.")
    return claims


def _exchange(http, client, **fields):
    r = http.post(AUTH+"/api/accounts/oauth/token",
                  data=dict(client_id=client, resource=RESOURCE, **fields))
    if r.status_code != 200:
        try:
            error=r.json().get("error")
            code=error.get("code") if isinstance(error,dict) else error
        except Exception:
            code=None
        if fields.get("grant_type")=="refresh_token" and code in (
                "invalid_grant","invalid_refresh_token","token_expired","refresh_token_expired",
                "refresh_token_invalidated","refresh_token_reused"):
            raise SessionExpired("ChatGPT session expired. Continue with ChatGPT again.")
        if r.status_code>=500 or r.status_code in (408,429) or code in ("temporarily_unavailable","server_error"):
            raise PlanUnavailable(f"ChatGPT sign-in is temporarily unavailable ({r.status_code}). Try again. No API fallback.")
        raise PlanError("ChatGPT authentication failed. Continue with ChatGPT again.")
    return r.json()


def _credentials(tokens, old=None):
    if tokens.get("token_type","").lower() != "bearer" or not all(
            tokens.get(k) for k in ("access_token","refresh_token","expires_in")):
        raise PlanError("OpenAI did not return renewable credentials.")
    scopes = tokens.get("scope",(old or {}).get("scope",""))
    return dict(access=tokens["access_token"], refresh=tokens["refresh_token"],
                identity=tokens.get("id_token") or (old or {}).get("identity"),
                expires=time.time()+int(tokens["expires_in"]), scope=scopes)


def _callback(old, host):
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    result = {}
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            u = urlsplit(self.path)
            params = parse_qs(u.query)
            if (u.path!="/auth/callback" or self.headers.get("Host") != address
                    or params.get("state") != [state] or any(len(v)!=1 for v in params.values())):
                self.send_error(400)
                return
            result.update({k:v[0] for k,v in params.items()})
            self.send_response(200)
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Type","text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Return to DeskPilot to check your sign-in. You can close this tab.")
    class Server(http.server.HTTPServer):
        def get_request(self):
            sock, addr = super().get_request()
            sock.settimeout(3)
            return sock, addr
    with Server(("127.0.0.1",0),Handler) as server:
        address = "127.0.0.1:%d"%server.server_port
        redirect = "http://"+address+"/auth/callback"
        query = dict(client_id=old.get("client","dynamic_agent_client"),ext_agent_host_id=host,
                     response_type="code",redirect_uri=redirect,scope=SCOPE,resource=RESOURCE,
                     state=state,nonce=nonce,code_challenge=challenge,code_challenge_method="S256")
        if not old:
            query["agent_name_hint"]="DeskPilot"
        elif old.get("identity"):
            query["id_token_hint"]=old["identity"]
        elif old.get("email"):
            query["login_hint"]=old["email"]
        if not webbrowser.open(AUTH+"/api/accounts/authorize?"+urlencode(query)):
            raise PlanError("Could not open your system browser.")
        deadline = time.monotonic()+240
        server.timeout=1
        while not result and time.monotonic()<deadline:
            server.handle_request()
    client=result.get("client_id",old.get("client"))
    if (not result.get("code") or result.get("error") or not client or client=="dynamic_agent_client"
            or (old and client!=old["client"])):
        raise PlanError("ChatGPT sign-in expired, was declined, or returned another registration.")
    return client,dict(grant_type="authorization_code",code=result["code"],
                       redirect_uri=redirect,code_verifier=verifier),nonce


def _off(row,why):
    """Turn plan use off and note why. Requests that were already on their way fail too, a little later,
    so the first reason stays, except that the user has the last word. `on`: it was on until the session
    ended, and nothing else has spoken against it since. Only then does signing in again turn it on."""
    ended=why in ("session","renewal")
    if row.get("confirmed") or why=="user" or not row.get("off"):
        row["off"]=dict(why=why,at=time.time(),on=ended and bool(row.get("confirmed")))
    elif not ended:
        row["off"]["on"]=False
    row["confirmed"]=False


def _why(row):
    off=row.get("off") or {}
    if row.get("confirmed") or off.get("why") not in WHY:
        return ""
    return WHY[off["why"]]+", "+time.strftime("%Y-%m-%d %H:%M",time.localtime(off["at"]))


def _paused(row):
    if row.get("limited"):
        return REACHED
    return LIMIT.replace("DeskPilot.","DeskPilot: "+_why(row)+".",1) if _why(row) else LIMIT


def _sign_in(row):
    ended=(row.get("off") or {}).get("why") in ("session","renewal","denied")
    return _why(row)+". "+SIGN_IN if ended else SIGN_IN


def _signed_out(row,*keep):
    return {k:row[k] for k in ("client","sub","email","welcomed",*keep) if k in row}


def login(key=""):
    if not LOGIN.acquire(False):
        raise PlanError("A ChatGPT sign-in is already open.")
    try:
        with _vault() as db:
            old = db["accounts"][key] if key else {}
            host = db["host"]
        client, fields, nonce = _callback(old,host)
        with _http() as http:
            tokens = _exchange(http,client,**fields)
            identity = _identity(http,tokens["id_token"],client,nonce)
        if old and identity["sub"] != old["sub"]:
            raise PlanError("The selected account does not match.")
        key = hashlib.sha256(client.encode()).hexdigest()[:32]
        with _vault() as db:
            previous=db["accounts"].get(key,{})
            if previous and previous["sub"]!=identity["sub"]:
                raise PlanError("Account mismatch.")
            row=db["accounts"][key]=dict(client=client,sub=identity["sub"],email=identity.get("email",""),
                confirmed=False, welcomed=previous.get("welcomed",False),
                **{k:previous[k] for k in ("limited","off","models") if k in previous}, **_credentials(tokens))
            # The same account again: plan use stays as it was. A session that ended is no reason to
            # turn it off. A pause of the user's own, a limit or a refusal still is.
            off=previous.get("off") or {}
            if _granted(row) and not row.get("limited") and (previous.get("confirmed") or off.get("on")):
                row["confirmed"]=True
                row.pop("off",None)
            else:
                if off.get("why") in ("session","renewal"):
                    row.pop("off")               # that is over: it was off before
                _off(row,"new")
        return key
    finally:
        LOGIN.release()


def _granted(row):
    return {"resource.invoke","chatgpt.tokens.use.direct"}.issubset(row.get("scope","").split())


def status():
    if not (ROOT/"accounts.bin").exists():
        return []
    with _vault() as db:
        return [dict(id=k,label=(v.get("email") or "ChatGPT")+" · "+k[:6],
                     connected=bool(v.get("access")), allowed=_granted(v),
                     limited=bool(v.get("limited")), confirmed=bool(v.get("confirmed")), welcomed=v.get("welcomed",False),
                     why=_why(v))
                for k,v in db["accounts"].items()]


def logout(key):
    revoked=False
    with _vault() as db:
        row=db["accounts"][key]
        try:
            with _http() as http:
                endpoint=_trusted(_discover(http)["revocation_endpoint"])
                revoked=http.post(endpoint,data=dict(token=row["refresh"],client_id=row["client"],
                                       token_type_hint="refresh_token")).status_code==200
        except Exception:
            pass
        db["accounts"][key]=_signed_out(row)
    return revoked


def confirm(key,enabled,*,limited=False,why="user"):
    with _vault() as db:
        row=db["accounts"][key]
        if enabled and not (row.get("access") and _granted(row)):
            raise PlanError("Sign in and authorize ChatGPT plan use first.")
        if enabled is True:
            row.pop("off",None)
        else:
            _off(row,"limit" if limited else why)
        row.update(confirmed=enabled is True,welcomed=True,limited=False if enabled else limited or row.get("limited",False))


def blocked(url):
    """Why a request to this connection would be refused before it leaves, or "". No network. This runs in
    the window's own thread, so it gives up after a second: a renewal can hold the store for longer, and on
    Linux the key comes from another program. Then the request itself says what is wrong."""
    if not is_plan(url):
        return ""
    said=[]
    def look():
        try:
            with _vault(wait=False) as db:
                row=db["accounts"].get(_record_id(url),{})
            if not row.get("access") or not _granted(row):
                said.append(_sign_in(row))
            elif not row.get("confirmed"):
                said.append(_paused(row))
        except Exception:
            pass
    t=threading.Thread(target=look,name="plan-blocked",daemon=True)
    t.start()
    t.join(1)
    return said[0] if said else ""


def _access(url,model=None):
    key=_record_id(url)
    with _vault() as db:
        row=db["accounts"].get(key,{})
        if not row.get("access") or not _granted(row):
            raise PlanError(_sign_in(row))
        if model is not None:
            if not row.get("confirmed"):
                raise PlanError(_paused(row))
            if not model or model not in row.get("models",[]):
                raise PlanError("Refresh the ChatGPT model list and select an available model.")
        renew=row["expires"] < time.time()+90
        try:
          for last in (False,True):
            if renew:
                with _http() as http:
                    tokens=_exchange(http,row["client"],grant_type="refresh_token",refresh_token=row["refresh"])
                # The old refresh token is spent now. Store its replacement before any
                # other step can fail, or the next renewal signs the user out.
                row.update(_credentials(tokens,row),unverified=bool(tokens.get("id_token") or row.get("unverified")))
                _save(db)
                if not _granted(row):
                    raise PlanError("ChatGPT plan access was withdrawn.")
            if row.get("unverified"):
                # An outage here leaves the token stored but unused until this check passes.
                try:
                    with _http() as http:
                        identity=_identity(http,row["identity"],row["client"],None)
                except Exception as e:
                    # Stored during an outage and expired since. Renewing brings a fresh one.
                    if last or renew or type(e).__name__!="ExpiredSignatureError":
                        raise
                    renew=True
                    continue
                if identity["sub"]!=row["sub"]:
                    db["accounts"][key]=_signed_out(row)
                    raise SessionExpired("ChatGPT account changed. Continue with ChatGPT again.")
                row["unverified"]=False
            break
        except SessionExpired:
            if db["accounts"][key] is row:       # the same account: signing in again carries on
                _off(row,"session")
                db["accounts"][key]=_signed_out(row,"limited","off","models")
            raise
        except PlanUnavailable:
            raise
        except PlanError:
            _off(row,"renewal" if _granted(row) else "denied")
            raise
        return row["access"]


def _error(url,code,status=0):
    global last_limit_notice
    if code=="subscription_sharing_usage_limit_exceeded":
        confirm(_record_id(url),False,limited=True)
        last_limit_notice=time.time_ns()//1000000
        raise PlanError(REACHED)
    if code=="subscription_sharing_usage_unavailable":
        raise PlanError("ChatGPT could not check availability. Try again later. No API fallback.")
    if status==429 or code in ("rate_limit_exceeded","rate_limit_error"):
        raise PlanError("ChatGPT rate limited this request. Try again later or check Manage usage. No API fallback.")
    if code=="subscription_sharing_unsupported_capability":
        raise PlanRequestRejected("This request uses an unsupported ChatGPT capability. Check the model and tools.")
    if code=="subscription_sharing_user_not_eligible":
        confirm(_record_id(url),False,why="eligible")
        raise PlanError("ChatGPT plan usage is unavailable for this account or workspace.")
    if status in (401,403) or str(code).startswith(("subscription_sharing_","chatpass_")):
        confirm(_record_id(url),False,why="session" if status==401 else "denied")
        if status==401:
            raise PlanError("ChatGPT session expired. Reconnect in Settings > Connections.")
        raise PlanError(DENIED)
    safe=code if re.fullmatch(r"[A-Za-z0-9_]{1,72}",str(code or "")) else "request_failed"
    if status>=500:
        raise PlanUnavailable(f"ChatGPT is temporarily unavailable ({status}, {safe}). No API fallback.")
    exc = PlanRequestRejected if (status in (400,422) or
                                  code in ("unsupported_parameter","unknown_parameter")) else PlanError
    raise exc(f"ChatGPT plan request failed ({status or 'stream'}, {safe}). No API fallback.")


def _check(r,url):
    if r.status_code!=200:
        try:
            body=json.loads(r.read())
            code=(body.get("error") or body).get("code")
        except Exception:
            code=None
        _error(url,code,r.status_code)


def catalog(url):
    token=_access(url)
    with _http() as http:
        r=http.get(RESOURCE+"/models",headers={"Authorization":"Bearer "+token})
        _check(r,url)
        models=[dict(id=m["slug"],display_name=m.get("display_name") or m["slug"],
                     context_length=m.get("context_window") or m.get("context_length") or 0)
                for m in r.json()["models"] if m.get("visibility")=="list" and m.get("slug")]
    with _vault() as db:
        row=db["accounts"][_record_id(url)]
        if row.get("access")!=token:
            raise PlanError("ChatGPT session changed. Refresh the model list.")
        row["models"]=[m["id"] for m in models]
    return models


def _content(value):
    if isinstance(value,str):
        return value
    parts=[]
    for part in value or []:
        if part.get("type") in ("text","input_text","output_text"):
            parts.append(dict(type="input_text",text=part.get("text","")))
        elif part.get("type")=="image_url":
            image=part["image_url"]
            parts.append(dict(type="input_image",image_url=image["url"],detail=image.get("detail","auto")))
        else:
            raise PlanError("Unsupported ChatGPT attachment type.")
    return parts


BROWSER_LOADER = "load_browser_tools"
BROWSER_READY = "Playwright tools loaded. Use the available browser tools directly. No browser action was taken."
_LOAD_SCHEMA = dict(type="function", function=dict(
    name=BROWSER_LOADER,
    description=("Call once to load Playwright tools for browsing, inspecting or testing websites, "
                 "clicking, forms and screenshots. If browser tools are already listed, use them directly. "
                 "Loading opens no pages and grants no permissions."),
    parameters={"type":"object", "properties":{}, "additionalProperties":False}))


def browser_catalog(tools, browser_names, messages):
    """Offer discovery only for enabled tools. Reconstruct state from this chat, never settings."""
    names = tuple(t["function"]["name"] for t in tools if t["function"]["name"] in browser_names)
    if not names:
        return tools, None
    # Ignore user text, refused or stopped calls, and results for unrelated tools.
    # Use original messages here: older results can be shortened on the wire.
    pending = set()
    loaded = None
    for m in messages:
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or ():
                fn = (call.get("function") or {}).get("name")
                if fn == BROWSER_LOADER and call.get("id"):
                    pending.add(call["id"])
                elif fn in browser_names:
                    # Existing browser work from before this update (or after a
                    # handoff without the loader) already needs the original tools.
                    return tools, None
        elif (m.get("role") == "tool" and m.get("name") == BROWSER_LOADER
              and m.get("tool_call_id") in pending and m.get("content") == BROWSER_READY):
            loaded = (m["tool_call_id"], names)
            break
    visible = [t for t in tools if t["function"]["name"] not in browser_names]
    visible.append(_LOAD_SCHEMA)
    if loaded:
        visible.extend(t for t in tools if t["function"]["name"] in browser_names)
    return visible, loaded


def _declare_browser(items, tools, activation):
    """Place a developer declaration after the entire discovery call's output batch.

    Derive every schema from the filtered request, never the transcript. If
    trimming removed the anchor, keep this request's ordinary namespace.
    """
    call_id, names = activation
    after = next((i+1 for i,x in enumerate(items)
                  if x.get("type") == "function_call_output" and x.get("call_id") == call_id), None)
    if not after:
        return tools
    while after < len(items) and items[after].get("type") == "function_call_output":
        after += 1
    browser = [t for t in tools if t["name"] in names]
    if not browser:
        return tools
    # These functions have their own server-qualified names. They are plain
    # functions in additional_tools, not members of the deskpilot namespace.
    for item in items[after:]:
        if item.get("type") == "function_call" and item["name"] in names:
            item.pop("namespace", None)
    items.insert(after, dict(type="additional_tools", role="developer", tools=browser))
    return [t for t in tools if t["name"] not in names]


def build_request(kw):
    """Explicit allowlist. Never forward profile headers, API keys or provider-specific extras."""
    items=[]
    for m in kw["messages"]:
        role=m["role"]
        if role=="tool":
            items.append(dict(type="function_call_output",call_id=m["tool_call_id"],
                              output=_content(m.get("content") or "")))
            continue
        if role not in ("system","developer","assistant","user"):
            raise PlanError("Unsupported message role for ChatGPT plan.")
        if m.get("content"):
            items.append(dict(role="developer" if role=="system" else role,content=_content(m["content"])))
        for call in m.get("tool_calls") or []:
            fn=call["function"]
            items.append(dict(type="function_call",call_id=call["id"],namespace="deskpilot",
                              name=fn["name"],arguments=fn["arguments"]))
    body=dict(model=kw["model"],input=items,store=False,stream=True)
    tools=[]
    if kw.get("tool_choice")!="none":
        for t in kw.get("tools") or []:
            f=t["function"]
            tools.append(dict(type="function",name=f["name"],description=f.get("description",""),
                              parameters=f.get("parameters",{"type":"object","properties":{}}),strict=False))
    if tools and kw.get("_browser_activation"):
        tools = _declare_browser(items, tools, kw["_browser_activation"])
    if tools:
        body["tools"]=[dict(type="namespace",name="deskpilot",
                             description="DeskPilot local tools, subject to user permissions.",tools=tools)]
    extra=kw.get("extra_body") or {}
    effort=(kw.get("reasoning_effort") or extra.get("reasoning_effort")
            or (extra.get("chat_template_kwargs") or {}).get("reasoning_effort"))
    if effort in ("low","medium","high","xhigh"):
        body["reasoning"]={"effort":effort}
    return body


def request_signature(body):
    """Compare the final Responses body, without storing input or tool text."""
    def digest(value):
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        return hashlib.sha256(raw).digest()
    def kind(item):
        if item.get("type") == "additional_tools":
            return "tools"
        if item.get("type") == "function_call":
            return "tool_call"
        if item.get("type") == "function_call_output":
            return "tool_result"
        return {"developer": "instructions", "user": "user",
                "assistant": "assistant"}.get(item.get("role"), "other")
    try:
        options = {k:v for k,v in body.items() if k not in ("input", "tools")}
        return (digest(options), digest(body.get("tools")),
                tuple((kind(item),digest(item)) for item in body["input"]))
    except Exception:
        return None  # Diagnostics must not interrupt a stream.


def compare_request(recent, key, current):
    """First differing input for a single chat and connection, during this run."""
    old = recent.pop(key, None)
    recent[key] = current
    if len(recent) > 16:
        recent.pop(next(iter(recent)))
    count = 0
    total = len(old[2]) if old else 0
    if not old:
        change = "baseline"
    elif old[0] != current[0]:
        change = "options"
    elif old[1] != current[1]:
        change = "tools"
    else:
        for prior, item in zip(old[2],current[2]):
            if prior != item:
                change = item[0] if prior[0] == item[0] else "other"
                break
            count += 1
        else:
            n = len(current[2])
            change = "unchanged" if n == total else "appended" if n > total else "shorter"
    return dict(prefix_kind=change, prefix_count=count, prefix_total=total)


def helper_comparison(recent, url, kw, usage, chat=""):
    """How a request to ChatGPT differs from the one before it (in this chat). {} for every other server. An interrupted
    request has no `usage`: it is not compared, and the next one is not compared with it."""
    if not usage or not is_plan(url):
        return {}
    try:
        current = request_signature(build_request(kw))
        if current:
            return compare_request(recent, (chat, url), current)
    except Exception:
        pass  # Measurements must never break a review or lose a completed reply.
    return {}


def _events(response):
    data=[]
    for line in response.iter_lines():
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            raw="\n".join(data)
            data=[]
            if raw=="[DONE]":
                break
            yield json.loads(raw)
    if data and data!=["[DONE]"]:
        yield json.loads("\n".join(data))


class _Stream:
    def __init__(self,url,body,timeout,*,session_id=None):
        self.url,self.body,self.timeout=url,body,timeout
        # Only DeskPilot-generated UUIDs, never headers from the model, MCP or a profile.
        self.session_id = str(uuid.UUID(session_id)) if session_id is not None else None
        self.closed=False
        self.response=None
        self.cache_observer=None
        self.last_progress=None

    def close(self):
        self.closed=True
        if self.response:
            self.response.close()

    def __iter__(self):
        try:
            if self.closed:
                return
            token=_access(self.url,self.body["model"])
            with _http() as http:
                if self.closed:
                    return
                headers = {"Authorization":"Bearer "+token, "Accept":"text/event-stream"}
                if self.session_id:
                    headers["session-id"] = self.session_id
                with http.stream("POST", RESOURCE+"/responses",json=self.body,timeout=self.timeout,
                                 headers=headers) as r:
                    self.response=r
                    _check(r,self.url)
                    yield from self._chunks(r)
        except PlanError:
            raise
        except Exception as exc:
            error = PlanError("ChatGPT connection interrupted. Check sign-in and network. No API fallback.")
            error.cause = type(exc).__name__     # for the log: this one text covers every local failure
            raise error from None
        finally:
            self.close()

    def _chunks(self,r):
        model=self.body["model"]
        def chunk(text="",calls=None,finish=None,usage=None):
            delta=NS(content=text,tool_calls=calls or [],role="assistant",model_extra={})
            return NS(model=model,choices=[NS(delta=delta,finish_reason=finish,index=0)],
                      usage=usage,model_extra={"provider":"ChatGPT plan"})
        def sign(name="",text="",index=None):
            # Only a finished tool request counts, and thinking is not shown. These say that one of them is
            # being written, so that a long reply does not look like silence and an endless one can be stopped.
            return NS(model=model,choices=[],usage=None,model_extra={"provider":"ChatGPT plan"},
                      sign=NS(name=name,text=text,index=index))
        writing={}
        # An assistant may emit several message items (e.g. a status note
        # followed by a report). Keep the boundary between messages, without
        # ever putting whitespace between deltas from the same message.
        streamed=False
        previous_index=previous_id=None
        previous_tail=""
        def separate(text):
            return "\n" if previous_tail and previous_tail not in "\r\n" and not text.startswith(("\n","\r")) else ""
        allowed={f["name"] for ns in self.body.get("tools",[]) for f in ns["tools"]}
        added={f["name"] for item in self.body.get("input",[]) if item.get("type")=="additional_tools"
               for f in item["tools"] if f.get("type")=="function"}
        for ev in _events(r):
            if self.closed:
                return
            kind=ev.get("type")
            # Count real generation, including hidden reasoning and function
            # arguments. Keepalives and repeated status events are not progress.
            if (kind in ("response.created","response.output_item.added",
                         "response.output_item.done","response.completed")
                    or (isinstance(kind,str) and kind.startswith("response.")
                        and kind.endswith(".delta") and ev.get("delta"))):
                self.last_progress=time.monotonic()
            response=ev.get("response") or {}
            reason=(response.get("incomplete_details") or {}).get("reason") if kind=="response.incomplete" else ""
            cut={"max_output_tokens":"length","content_filter":"content_filter"}.get(reason)
            if kind in ("error","response.failed","response.incomplete","response.cancelled") and not cut:
                error=response.get("error") or ev.get("error") or ev
                _error(self.url,error.get("code") or kind.replace(".","_"))
            if kind in ("response.output_text.delta","response.refusal.delta"):
                delta=ev["delta"]
                if delta:
                    index,item_id=ev.get("output_index"),ev.get("item_id")
                    if ((index is not None and previous_index is not None and index!=previous_index)
                            or (item_id and previous_id and item_id!=previous_id)):
                        delta=separate(delta)+delta
                    previous_index,previous_id=index,item_id
                    previous_tail=delta[-1]
                    streamed=True
                    yield chunk(delta)
            index,item=ev.get("output_index"),ev.get("item") or {}
            if kind=="response.output_item.added" and item.get("type") in ("function_call","reasoning"):
                writing[index]=str(item.get("name") or "")
                yield sign(writing[index],"",index)
            elif kind=="response.function_call_arguments.delta":
                yield sign(writing.get(index) or "request",str(ev.get("delta") or ""),index)
            elif kind in ("response.reasoning_summary_text.delta","response.reasoning_text.delta"):
                yield sign("",str(ev.get("delta") or ""),index)
            if kind!="response.completed" and not cut:
                continue
            if not cut and (response.get("status","completed")!="completed" or response.get("error")):
                _error(self.url,(response.get("error") or {}).get("code"))
            calls=[]
            text=[]
            for item in response.get("output",[]):
                if item["type"]=="function_call":
                    permitted = ((item["name"] in allowed and item.get("namespace","deskpilot")=="deskpilot")
                                 or (item["name"] in added and item.get("namespace") is None))
                    usable = (permitted and item.get("call_id") and item.get("status","completed")=="completed"
                              and item["call_id"] not in [c.id for c in calls])
                    # Without a name nothing can run it. The caller asks for it again.
                    calls.append(NS(index=len(calls),id=item.get("call_id") or "",type="function",
                                    function=NS(name=item["name"] if usable else "",arguments=item["arguments"])))
                elif item["type"]=="message" and not streamed:
                    message="".join(p.get("text") or p.get("refusal") or "" for p in item.get("content",[]))
                    if message:
                        text.append(separate(message)+message)
                        previous_tail=message[-1]
            u=response.get("usage") or {}
            usage=dict(prompt_tokens=u.get("input_tokens"),completion_tokens=u.get("output_tokens"),
                       total_tokens=u.get("total_tokens",0),completion_tokens_details=u.get("output_tokens_details",{}),
                       prompt_tokens_details=u.get("input_tokens_details",{}))
            # Used only by the synthetic plan test. Keep response IDs out of the
            # usage record, transcript, ordinary client results and web bridge.
            if self.cache_observer is not None:
                self.cache_observer(response.get("id"),response.get("prompt_cache_diagnostics"))
            yield chunk("" if streamed else "".join(text),calls,cut or ("tool_calls" if calls else "stop"),usage)
            return
        raise StreamInterrupted(EARLY_END)


class Client:
    """DeskPilot's shared completions interface, backed only by the authorized Responses route."""
    def __init__(self,url,timeout=300,*,_session=None):
        self.url,self.timeout=url,timeout
        # Every new helper, reviewer or workflow receives a dedicated client.
        # A kept agent also keeps that client when the lead assigns follow-ups.
        self._session = _session or uuid.uuid4()
        self.chat=NS(completions=self)

    def with_options(self,timeout=None,**unused):
        return Client(self.url,timeout or self.timeout,_session=self._session)

    def for_chat(self, chat_id, model, role="main"):
        """Give a reopened chat the same opaque cache routing ID on this registration.

        ChatGPT uses the Responses session-id header for cache affinity. Derive it
        only from local scope IDs, never from messages, credentials or a profile
        label. This is a routing hint. Each request still carries the full input.
        """
        if not chat_id:
            return self
        scope = json.dumps(["deskpilot.responses.v1", _record_id(self.url), role, chat_id, model],
                           ensure_ascii=True, separators=(",", ":"))
        return Client(self.url,self.timeout,_session=uuid.uuid5(uuid.NAMESPACE_URL,scope))

    def close(self):
        pass

    def create(self,**kw):
        stream=_Stream(self.url,build_request(kw),kw.get("timeout") or self.timeout,
                       session_id=str(self._session))
        if kw.get("stream"):
            return stream
        text=[]
        for ch in stream:
            if not ch.choices:
                continue
            c=ch.choices[0]
            text.append(c.delta.content or "")
            if c.finish_reason:
                msg=NS(content="".join(text),tool_calls=c.delta.tool_calls,role="assistant",model_extra={})
                return NS(model=ch.model,choices=[NS(message=msg,finish_reason=c.finish_reason)],
                          usage=ch.usage,model_extra=ch.model_extra)
        raise PlanError("ChatGPT returned no completion.")


def settings_action(action,key="",model=""):
    """Small public bridge. Never return OAuth fields, URLs from the callback, or server errors."""
    try:
        if action=="usage":
            webbrowser.open(USAGE)
            return {"ok":True}
        if action=="login":
            key=login(key)
        elif action=="logout":
            if not logout(key):
                raise PlanError("Signed out locally. Revoke DeskPilot in ChatGPT settings, too.")
        elif action=="welcome":
            with _vault() as db:
                db["accounts"][key]["welcomed"]=True
        elif action=="pause":
            confirm(key,False)
        elif action=="confirm":
            confirm(key,True)
        elif action not in ("status","models"):
            raise PlanError("Unknown ChatGPT action.")
        accounts=status()
        selected=next((a for a in accounts if a["id"]==key),None)
        models=catalog(PLAN+key) if action=="models" and selected else []
        return dict(ok=True,accounts=accounts,selected=key,models=models)
    except PlanError as e:
        return dict(ok=False,message=str(e))
    except Exception:
        return dict(ok=False,message="Could not complete ChatGPT sign-in or model lookup. Check the browser, secure storage and network.")

