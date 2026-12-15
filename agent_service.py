"""Serviço local usado pelo módulo do frontend do Zabbix (zabbix_module/claude_agent).

Só o PHP do Zabbix fala com este serviço: toda chamada exige a chave AGENT_SERVICE_KEY e traz o
usuário logado (X-Zbx-User) e o sessionid dele (X-Zbx-Token). O Claude e as alterações usam esse
sessionid, então valem as permissões do próprio usuário no Zabbix.

A conversa roda em segundo plano e o módulo busca os eventos por polling, para não prender um
processo PHP durante a resposta. Rode com UM processo só (o estado das tarefas fica em memória).
"""
from __future__ import annotations

import hmac
import json
import os
import re
import threading
import time
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException

import app as core
import changes
from zabbix_client import ZabbixAPI

SERVICE_KEY = os.getenv("AGENT_SERVICE_KEY", "").strip()
MAX_JOBS = int(os.getenv("AGENT_MAX_JOBS", "3"))
JOB_TTL = 900  # segundos que o resultado de uma conversa terminada fica disponível
SESSIONS_FILE = core.BASE / "sessions.json"  # session_id do Claude -> usuário dono

api = FastAPI(title="Agente Zabbix + Claude (serviço do módulo)", docs_url=None, redoc_url=None, openapi_url=None)
JOBS: dict[str, dict] = {}
_lock = threading.Lock()


class User:
    def __init__(self, x_agent_key: str = Header(""), x_zbx_user: str = Header(""), x_zbx_token: str = Header("")):
        if not SERVICE_KEY or not hmac.compare_digest(x_agent_key.encode(), SERVICE_KEY.encode()):
            raise HTTPException(401, "Chave do serviço inválida")
        if not re.fullmatch(r"\d+", x_zbx_user) or not re.fullmatch(r"[a-zA-Z0-9]{32,64}", x_zbx_token):
            raise HTTPException(400, "Usuário do Zabbix não informado")
        self.id = x_zbx_user
        self.token = x_zbx_token

    def client(self) -> ZabbixAPI:
        return ZabbixAPI(token=self.token)


def _sessions() -> dict[str, str]:
    try:
        return json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _own_session(session_id: str, user_id: str) -> None:
    with _lock:
        data = _sessions()
        if data.get(session_id) != user_id:
            data[session_id] = user_id
            SESSIONS_FILE.write_text(json.dumps(data), encoding="utf-8")


def _job(job_id: str, user: User) -> dict:
    job = JOBS.get(job_id)
    if not job or job["user"] != user.id:
        raise HTTPException(404, "Conversa em andamento não encontrada (o serviço pode ter reiniciado)")
    return job


def _worker(job: dict, body: core.ChatIn, env: dict[str, str]) -> None:
    try:
        for chunk in core._run_claude(body, env):
            event = json.loads(chunk[len("data: "):])
            if event.get("session_id"):
                _own_session(event["session_id"], job["user"])
            job["events"].append(event)
    except Exception as e:  # noqa: BLE001
        job["events"].append({"type": "error", "text": f"{type(e).__name__}: {e}"})
    finally:
        job["finished"] = time.time()


@api.post("/module/chat")
def chat(body: core.ChatIn, user: User = Depends()):
    if not body.message.strip():
        raise HTTPException(400, "Mensagem vazia")
    if body.session_id and _sessions().get(body.session_id) != user.id:
        body.session_id = None  # conversa de outro usuário (ou desconhecida): começa uma nova
    job_id = uuid.uuid4().hex
    body.req_id = job_id
    with _lock:
        now = time.time()
        for old in [k for k, j in JOBS.items() if j["finished"] and now - j["finished"] > JOB_TTL]:
            del JOBS[old]
        running = [j for j in JOBS.values() if not j["finished"]]
        if any(j["user"] == user.id for j in running):
            raise HTTPException(429, "Você já tem uma pergunta em andamento")
        if len(running) >= MAX_JOBS:
            raise HTTPException(429, "O agente está ocupado. Tente de novo em instantes.")
        job = JOBS[job_id] = {"user": user.id, "events": [], "finished": None}
    env = {"ZABBIX_MODE": "api", "ZABBIX_TOKEN": user.token, "AGENT_USER_ID": user.id}
    threading.Thread(target=_worker, args=(job, body, env), daemon=True).start()
    return {"job_id": job_id}


@api.get("/module/chat/{job_id}")
def poll(job_id: str, since: int = 0, user: User = Depends()):
    job = _job(job_id, user)
    done = job["finished"] is not None  # lido antes dos eventos para não perder o último
    events = job["events"][max(since, 0):]
    return {"events": events, "next": max(since, 0) + len(events), "done": done}


@api.post("/module/chat/{job_id}/stop")
def stop(job_id: str, user: User = Depends()):
    _job(job_id, user)
    return core.stop(job_id)


@api.get("/module/quick/{name}")
def quick(name: str, min_severity: int = 2, host: str = "", hours: float = 24, user: User = Depends()):
    try:
        client = None if name == "changes" else user.client()
        params = {"min_severity": min_severity, "host": host, "hours": hours}
        return {"ok": True, "rows": core._quick(name, params, client, user.id)}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


@api.post("/module/changes/{cid}/{op}")
def change(cid: str, op: str, user: User = Depends()):
    try:
        if op == "get":
            ch = changes.load_owned(cid, user.id)
        elif op == "confirm":
            ch = changes.confirm(cid, user.id, user.client())
        elif op == "cancel":
            ch = changes.cancel(cid, user.id)
        else:
            raise HTTPException(404, "Operação desconhecida")
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    return core._public(ch)


@api.get("/module/status")
def status(user: User = Depends()):
    out = core.status()
    out.pop("claude_bin", None)
    out.pop("zabbix_version", None)
    out.pop("zabbix_error", None)
    out["zabbix_mode"] = "api"
    try:
        client = user.client()
        client.call("host.get", {"output": ["hostid"], "limit": 1})  # valida a sessão do usuário
        out["zabbix_version"] = client.version
    except Exception as e:  # noqa: BLE001
        out["zabbix_error"] = str(e)
    return out


if __name__ == "__main__":
    import uvicorn
    if len(SERVICE_KEY) < 16:
        raise SystemExit("Defina AGENT_SERVICE_KEY no .env (mínimo 16 caracteres).")
    uvicorn.run(api, host=os.getenv("AGENT_SERVICE_HOST", "127.0.0.1"),
                port=int(os.getenv("AGENT_SERVICE_PORT", "8010")))
