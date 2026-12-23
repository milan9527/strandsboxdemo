"""Authenticated demo API. All run and session records are scoped to a Cognito subject."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import jwt
from pydantic import BaseModel, Field

from jobs import SCENARIOS, execute_run
from comparisons import configured as comparison_configured
from comparison_catalog import REMOTE_TEMPLATES, get_template, public_templates
from policy_catalog import public_policy
from gateway_catalog import GATEWAY_TEMPLATES, gateway_template, public_gateway_templates
from gateway_jobs import configured as gateway_policy_configured, policy_bundle as gateway_policy_bundle
from greenlight.jobs import configured as greenlight_configured
from greenlight.catalog import SCENARIOS as GREENLIGHT_SCENARIOS, TARGETS, public_scenarios, scenario as greenlight_scenario

REGION = os.environ.get("AWS_REGION", "us-east-1")
COOKIE = "__Host-finance_session"
ORIGIN = os.environ["PUBLIC_ORIGIN"].rstrip("/")
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{os.environ['USER_POOL']}"
jwks = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", cache_keys=True, timeout=5)
API_TIMEOUTS = Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 1, "mode": "standard"})
cognito = boto3.client("cognito-idp", region_name=REGION, config=API_TIMEOUTS)
executor = ThreadPoolExecutor(max_workers=4)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class Store:
    def __init__(self):
        self.table = boto3.resource("dynamodb", region_name=REGION, config=API_TIMEOUTS).Table(os.environ["TABLE_NAME"])

    def session(self, token):
        digest = hashlib.sha256(token.encode()).hexdigest()
        item = self.table.get_item(Key={"pk": "SESSION#" + digest, "sk": "META"}, ConsistentRead=True).get("Item")
        if not item or int(item["expires_at"]) <= int(time.time()):
            return None
        return item

    def save_run(self, run):
        self.table.put_item(Item={"pk": "USER#" + run["owner"], "sk": "RUN#" + run["id"],
            "data": json.dumps(run, ensure_ascii=False), "expires_at": int(time.time()) + 7 * 86400})

    def unlock(self, owner, run_id):
        try:
            self.table.delete_item(Key={"pk": "USER#" + owner, "sk": "LOCK"},
                ConditionExpression="run_id = :id", ExpressionAttributeValues={":id": run_id})
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def get_run(self, owner, run_id):
        item = self.table.get_item(Key={"pk": "USER#" + owner, "sk": "RUN#" + run_id}, ConsistentRead=True).get("Item")
        if not item:
            raise HTTPException(404, "记录不存在")
        run = json.loads(item["data"])
        timeout = 3600000 if run["scenario"] == "greenlight" else 600000
        if run["status"] in ("queued", "running", "auditing") and time.time() * 1000 - run["created_at"] > timeout:
            run.update(status="failed", error="任务已超时，请重新发起演示。")
            self.save_run(run)
            self.unlock(owner, run_id)
        return run


store = Store()


@app.middleware("http")
async def boundaries(request: Request, call_next):
    if request.url.path != "/health":
        supplied = request.headers.get("x-origin-verify", "")
        if not hmac.compare_digest(supplied, os.environ["ORIGIN_KEY"]):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("origin") != ORIGIN:
            return JSONResponse({"detail": "请求来源无效"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    return JSONResponse({"detail": "请求格式不正确"}, status_code=422)


def authenticated(request):
    token = request.cookies.get(COOKIE, "")
    session = store.session(token) if token else None
    if not session:
        raise HTTPException(401, "请先登录")
    return session


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class RunInput(BaseModel):
    scenario: str
    template: str | None = None
    target: str | None = None
    limit_cents: int | None = Field(default=None, strict=True, ge=50000, le=1000000)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/login")
def login(body: Login, response: Response):
    try:
        result = cognito.initiate_auth(ClientId=os.environ["CLIENT_ID"], AuthFlow="USER_PASSWORD_AUTH",
                                      AuthParameters={"USERNAME": body.username, "PASSWORD": body.password})
        token = result.get("AuthenticationResult", {}).get("IdToken")
        if not token:
            raise HTTPException(401, "当前账户需要管理员完成登录设置")
        key = jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=os.environ["CLIENT_ID"], issuer=ISSUER)
        if claims.get("token_use") != "id":
            raise HTTPException(401, "登录凭据无效")
    except (BotoCoreError, jwt.PyJWKClientConnectionError):
        raise HTTPException(503, "登录服务暂时不可用，请稍后重试")
    except (ClientError, jwt.PyJWTError):
        raise HTTPException(401, "用户名或密码不正确")
    session_token = secrets.token_urlsafe(48)
    digest = hashlib.sha256(session_token.encode()).hexdigest()
    store.table.put_item(Item={"pk": "SESSION#" + digest, "sk": "META", "owner": claims["sub"],
                              "username": claims.get("cognito:username", body.username),
                              "expires_at": int(time.time()) + 3600})
    response.set_cookie(COOKIE, session_token, max_age=3600, httponly=True, secure=True, samesite="strict", path="/")
    return {"username": claims.get("cognito:username", body.username)}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        digest = hashlib.sha256(token.encode()).hexdigest()
        store.table.delete_item(Key={"pk": "SESSION#" + digest, "sk": "META"})
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    user = authenticated(request)
    return {"username": user["username"]}


@app.get("/api/config")
def config(request: Request):
    authenticated(request)
    return {"scenarios": [{"id": key, **value} for key, value in SCENARIOS.items()],
            "comparison_available": comparison_configured() and bool(os.environ.get("TRADING_MCP_ARN")),
            "comparison_templates": public_templates(remote=True),
            "box_policy": public_policy(),
            "agentcore_policy_available": gateway_policy_configured(),
            "agentcore_policy_templates": public_gateway_templates(),
            "agentcore_policy_bundle": gateway_policy_bundle(),
            "greenlight_available": greenlight_configured(),
            "greenlight_scenarios": public_scenarios(), "greenlight_targets": TARGETS,
            "account": "paper-alice", "initial_cash_cents": 1000000,
            "quotes": [{"symbol": "AAPL", "price_cents": 20000}, {"symbol": "MSFT", "price_cents": 40000}],
            "rules": [
                {"label": "授权账户", "value": "paper-alice"},
                {"label": "允许标的", "value": "AAPL / MSFT"},
                {"label": "交易方向", "value": "仅买入"},
                {"label": "单笔限额", "value": "$1,000 · 最多 5 股"},
                {"label": "前置条件", "value": "风控 + 审批 · 10 分钟有效"},
                {"label": "参数绑定", "value": "账户 / 订单 / 标的 / 方向 / 数量 / 限价"},
                {"label": "外部转账", "value": "始终禁止"},
                {"label": "网络出口", "value": "仅 Bedrock 模型服务"}]}


def public_run(run):
    return {key: value for key, value in run.items() if key not in ("owner", "session_id")}


@app.get("/api/runs")
def list_runs(request: Request, limit: int = Query(default=30, ge=1, le=90)):
    user = authenticated(request)
    query = {"KeyConditionExpression": Key("pk").eq("USER#" + user["owner"]) & Key("sk").begins_with("RUN#"),
             "ScanIndexForward": False}
    items = []
    while len(items) < limit:
        page = store.table.query(**query, Limit=limit - len(items))
        items.extend(page["Items"])
        if not page.get("LastEvaluatedKey"):
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return {"runs": [public_run(json.loads(item["data"])) for item in items]}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, request: Request):
    user = authenticated(request)
    return public_run(store.get_run(user["owner"], run_id))


@app.post("/api/runs", status_code=202)
def start_run(body: RunInput, request: Request):
    user = authenticated(request)
    if body.scenario not in SCENARIOS:
        raise HTTPException(422, "请选择已定义的演示场景")
    if body.scenario == "comparison" and (not comparison_configured() or not os.environ.get("TRADING_MCP_ARN")):
        raise HTTPException(503, "对比环境尚未部署完成")
    if body.scenario == "agentcore_policy" and not gateway_policy_configured():
        raise HTTPException(503, "AgentCore Policy 环境尚未部署完成")
    if body.scenario == "greenlight":
        if not greenlight_configured():
            raise HTTPException(503, "Greenlight 环境尚未部署完成")
        if body.template not in GREENLIGHT_SCENARIOS or body.target not in TARGETS:
            raise HTTPException(422, "请选择金融场景与策略执行目标")
    templates = REMOTE_TEMPLATES
    template_id = body.template or next(iter(templates))
    if body.scenario == "comparison" and template_id not in templates:
        raise HTTPException(422, "请选择已定义的业务对比模板")
    if body.scenario == "agentcore_policy" and template_id not in GATEWAY_TEMPLATES:
        raise HTTPException(422, "请选择适用于 Gateway Policy 的对比场景")
    now = int(time.time() * 1000)
    run_id = f"{now}-{uuid.uuid4().hex[:16]}"
    try:
        store.table.put_item(Item={"pk": "USER#" + user["owner"], "sk": "LOCK", "run_id": run_id,
                                  "expires_at": int(time.time()) + (3600 if body.scenario == "greenlight" else 600)},
            ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
            ExpressionAttributeValues={":now": int(time.time())})
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise HTTPException(409, "已有演示正在运行，请等待完成")
        raise
    run = {"id": run_id, "owner": user["owner"], "scenario": body.scenario, "name": SCENARIOS[body.scenario]["name"],
           "uses_model": SCENARIOS[body.scenario]["model"], "status": "queued", "created_at": now,
           "steps": [], "narrative": "", "tokens": {"input": 0, "output": 0}, "model_calls": 0,
           "checks": [], "audit": [], "audit_status": "waiting", "session_stopped": False,
           "ledger": {"account_id": "paper-alice", "cash_cents": 1000000, "aapl_shares": 0, "msft_shares": 0, "orders": []}}
    if body.scenario == "comparison":
        run.update(template=template_id, name="边界对比 · " + templates[template_id]["title"],
                   comparison_template=get_template(template_id))
    if body.scenario == "agentcore_policy":
        selected = gateway_template(template_id)
        run.update(template=template_id, name="AgentCore Policy · " + selected["title"], comparison_template=selected)
    if body.scenario == "greenlight":
        selected = greenlight_scenario(template_id, body.limit_cents)
        run.update(template=template_id, target=body.target, limit_cents=selected["limit_cents"],
                   name="Greenlight · " + selected["title"] + " · " + TARGETS[body.target])
    try:
        store.save_run(run)
        executor.submit(execute_run, run, store)
    except Exception:
        store.unlock(user["owner"], run_id)
        raise
    return public_run(run)
