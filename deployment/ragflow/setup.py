"""Bootstrap a fresh, isolated RAGFlow 1.1 instance for the demonstration.

Only use with the loopback-only Compose stack in this directory. No external
model credentials are needed. State lives in var/ragflow, outside the source ZIP.
"""

import argparse
import base64
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / "var/ragflow"
BASE = "http://127.0.0.1:19380"
DOCUMENT = ROOT / "data/LAB-RULE-V1.md"
PROVIDER = "OpenAI-API-Compatible"
MODELS = [
    ("embedding", "bge-small-zh-v1.5", "lab-embed", 18882, 512),
]
DATASET = "lab-procurement-V1"
CHAT = "lab-procurement-rules"
SESSION = requests.Session()
SESSION.trust_env = False


def save(path, content):
    with path.open("x", encoding="utf-8") as target:
        target.write(content)


def init(gateway):
    env = PRIVATE / "compose.env"
    if not env.exists():
        keys = ["MYSQL", "ROOT", "ES", "CACHE", "STORAGE", "ADMIN"]
        content = "".join(f"RF_{k}=Lab5{secrets.token_hex(18)}\n" for k in keys)
        if gateway:
            import ipaddress

            content += f"MODEL_GATEWAY={ipaddress.IPv4Address(gateway)}\n"
        save(env, content + "RF_REGISTER=1\n")
    print("已准备 var/ragflow/compose.env。仅在首次注册期间开启注册。")


class ApiError(RuntimeError):
    def __init__(self, route, response, data):
        self.message = str(data.get("message") or "")
        super().__init__(
            f"{route.split('?')[0]} HTTP {response.status_code}，业务码 {data.get('code')}"
        )


def call(method, path, data=None, *, auth=None, files=None, login=False):
    response = SESSION.request(
        method,
        BASE + "/api/v1/" + path,
        json=data,
        files=files,
        headers={"Authorization": auth} if auth else {},
        timeout=90,
        allow_redirects=False,
    )
    body = response.json()
    if not response.ok or body.get("code") != 0:
        raise ApiError(path, response, body)
    if login:
        return response.headers["Authorization"]
    return body.get("data")


def account():
    pem = (PRIVATE / "public.pem").read_bytes()
    public_key = serialization.load_pem_public_key(pem)
    credentials = PRIVATE / "account.json"
    if not credentials.exists():
        save(
            credentials,
            json.dumps(
                {
                    "email": f"student-{secrets.token_hex(5)}@example.test",
                    "password": "Lab!" + secrets.token_hex(18),
                }
            ),
        )
    user = json.loads(credentials.read_text())
    # Same password representation as the RAGFlow v1.1 web client.
    cipher = public_key.encrypt(base64.b64encode(user["password"].encode()), padding.PKCS1v15())
    payload = {"email": user["email"], "password": base64.b64encode(cipher).decode()}
    if not (PRIVATE / "api.env").exists():
        try:
            call("POST", "users", {**payload, "nickname": "lab-procurement"})
        except ApiError as exc:
            if "already registered" not in exc.message:
                raise
    jwt = call("POST", "auth/login", payload, login=True)
    if not (PRIVATE / "api.env").exists():
        token = call("POST", "system/tokens", auth=jwt)["token"]
        save(PRIVATE / "api.env", f"RAGFLOW_BASE_URL={BASE}\nRAGFLOW_API_KEY={token}\n")
    print("本机课程账号登录成功，API 凭据仅存于本机。")
    return jwt


def models(jwt):
    existing = call("GET", "models", auth=jwt)
    if not any(m.get("provider_name") == PROVIDER for m in existing):
        try:
            call("PUT", "providers", {"provider_name": PROVIDER}, auth=jwt)
        except ApiError as exc:
            if not any(x in exc.message.lower() for x in ("duplicated", "already exist")):
                raise
    for kind, name, instance, port, length in MODELS:
        if not any(
            (m.get("model_name") or m.get("name")) == name
            and m.get("instance_name") == instance
            and m.get("provider_name") == PROVIDER
            for m in existing
        ):
            call(
                "POST",
                f"providers/{PROVIDER}/instances",
                {
                    "instance_name": instance,
                    "api_key": "local-model",
                    "region": "default",
                    "base_url": f"http://host.docker.internal:{port}/v1",
                    "model_info": [
                        {"model_type": [kind], "model_name": name, "max_tokens": length}
                    ],
                },
                auth=jwt,
            )
        call(
            "PATCH",
            "models/default",
            {
                "model_type": kind,
                "model_provider": PROVIDER,
                "model_instance": instance,
                "model_name": name,
            },
            auth=jwt,
        )
        print("已核对本地模型", name)


def api(method, route, data=None, **kwargs):
    auth = "Bearer " + dotenv_values(PRIVATE / "api.env")["RAGFLOW_API_KEY"]
    return call(method, route, data, auth=auth, **kwargs)


def items(data, key):
    return data if isinstance(data, list) else data[key]


def index(negative=False):
    suffix = "-T8" if negative else ""
    dataset_name, chat_name = DATASET + suffix, CHAT + suffix
    source = DOCUMENT.read_bytes()
    if negative:
        text, count = re.subn(
            r"(?m)^R04 .+$", "R04 支出口径。本批免收运费和安装费。", source.decode("utf-8")
        )
        if count != 1:
            raise ValueError("R04 未唯一定位，停止创建对照库")
        source = text.encode("utf-8")
    datasets = items(api("GET", f"datasets?name={dataset_name}"), "datasets")
    matched = next((d for d in datasets if d["name"] == dataset_name), None)
    if not matched:
        matched = api(
            "POST",
            "datasets",
            {
                "name": dataset_name,
                "language": "Chinese",
                "parse_type": 1,
                "parser_id": "general",
                "permission": "me",
                "parser_config": {"chunk_token_num": 120, "delimiter": "\n"},
            },
        )
    did = matched["id"]
    config = dotenv_values(PRIVATE / "api.env")
    if negative and did == config["RAGFLOW_DATASET_ID"]:
        raise RuntimeError("对照库必须独立")
    base = f"datasets/{did}"
    documents = items(api("GET", base + "/documents"), "docs")
    doc = next((d for d in documents if d["name"] == DOCUMENT.name), None)
    if not doc:
        uploaded = api(
            "POST",
            base + "/documents",
            files={"file": (DOCUMENT.name, source, "text/markdown")},
        )
        doc = uploaded[0]
    print("已核对制度文档", DOCUMENT.name)
    if not doc.get("chunk_count") and not doc.get("chunk_num"):
        api("POST", base + "/chunks", {"document_ids": [doc["id"]]})
    for _ in range(90):
        docs = items(api("GET", base + "/documents"), "docs")
        result = next(d for d in docs if d["id"] == doc["id"])
        n = result.get("chunk_count") or result.get("chunk_num")
        if n and str(result.get("run", "DONE")).upper() in ("DONE", "3"):
            print("解析完成，块数", n)
            break
        if str(result.get("run", "")).upper() in ("FAIL", "4", "CANCEL", "2"):
            raise RuntimeError("文档解析失败，请在 RAGFlow 中检查模型与任务日志")
        time.sleep(2)
    else:
        raise RuntimeError("文档解析等待超时")
    chats = items(api("GET", f"chats?name={chat_name}"), "chats")
    chat = next((c for c in chats if c["name"] == chat_name), None)
    if not chat:
        chat = api("POST", "chats", {"name": chat_name, "dataset_ids": [did], "llm_id": ""})
    if negative and chat["id"] == config["RAGFLOW_CHAT_ID"]:
        raise RuntimeError("对照助手必须独立")
    output = PRIVATE / ("negative.env" if negative else "api.env")
    for k, v in [("RAGFLOW_DATASET_ID", did), ("RAGFLOW_CHAT_ID", chat["id"])]:
        set_key(str(output), k, v, quote_mode="never")
    check(negative)


def check(negative=False):
    sys.path.insert(0, str(ROOT))
    from lab import policy, sources

    config = dotenv_values(PRIVATE / "api.env")
    if negative:
        alternate = dotenv_values(PRIVATE / "negative.env")
        config.update({k: alternate[k] for k in ("RAGFLOW_DATASET_ID", "RAGFLOW_CHAT_ID")})
    if config.get("RAGFLOW_BASE_URL") != BASE:
        raise ValueError("仅支持本机隔离实例")
    os.environ.update(config, RULE_PROVIDER="ragflow")
    bound = sources.assistants("V1")
    if len(bound) != 1:
        raise RuntimeError("未找到唯一的已绑定制度助手")
    found = sources.retrieve(bound[0], "V1")
    missing, conflicts = policy.assess("V1", found, "ragflow")
    if negative:
        if missing or len(conflicts) != 1 or not conflicts[0].startswith("R04 "):
            raise RuntimeError("未复现仅 R04 不同的对照条件")
        print("对照库五条齐全，仅 R04 冲突。独立助手和数据集编号保存在 var/ragflow/negative.env。")
        return
    if missing or conflicts:
        raise RuntimeError("、".join(missing + conflicts))
    print("已从 RAGFlow 取回五条 V1 原文，引用与正文校验通过。")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "provision", "check", "activate", "negative"])
    parser.add_argument("--gateway")
    args = parser.parse_args()
    PRIVATE.mkdir(parents=True, exist_ok=True)
    if args.action == "init":
        init(args.gateway)
    elif args.action == "negative":
        check()
        index(negative=True)
    elif args.action == "provision":
        models(account())
        index()
        set_key(str(PRIVATE / "compose.env"), "RF_REGISTER", "0", quote_mode="never")
        print("请用更新后的 compose.env 再次启动 Compose 以关闭注册。")
    else:
        check()
        if args.action == "activate":
            path = ROOT / ".env"
            if not path.exists():
                save(path, (ROOT / ".env.example").read_text())
            for k, v in dotenv_values(PRIVATE / "api.env").items():
                if k in (
                    "RAGFLOW_BASE_URL",
                    "RAGFLOW_CHAT_ID",
                    "RAGFLOW_API_KEY",
                    "RAGFLOW_DATASET_ID",
                ):
                    set_key(str(path), k, v)
            set_key(str(path), "RULE_PROVIDER", "ragflow", quote_mode="never")
            print("已更新 .env 中的本机 RAGFlow 配置。")
