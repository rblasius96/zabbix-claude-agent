"""Propostas de alteração no Zabbix.

O Claude (via MCP) só consegue CRIAR propostas. A execução acontece no servidor web
(app.py) quando o usuário clica em "Confirmar". Os dois processos compartilham as
propostas por arquivos JSON na pasta changes/. Tudo fica registrado em changes/audit.jsonl.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")
DIR = BASE / "changes"
DIR.mkdir(exist_ok=True)
AUDIT = DIR / "audit.jsonl"
_lock = threading.Lock()

ALWAYS_DENIED = {"user.login", "user.logout", "user.checkAuthentication", "apiinfo.version"}
# Usado quando ZABBIX_WRITE_DENY não está definida. script.* e action.* permitem executar comandos em hosts.
DEFAULT_DENY = ("user.,usergroup.,role.,token.,authentication.,mfa.,userdirectory.,settings.,"
                "housekeeping.,auditlog.,script.,action.")


def writes_enabled() -> bool:
    return os.getenv("ZABBIX_ALLOW_WRITE", "false").lower() == "true"


def ttl_seconds() -> int:
    return int(os.getenv("ZABBIX_CHANGE_TTL_MIN", "30")) * 60


def validate_method(method: str) -> None:
    if not re.fullmatch(r"[a-z]+\.[a-zA-Z]+", method or ""):
        raise ValueError(f"Método inválido: {method!r}")
    if method.endswith(".get"):
        raise ValueError("Métodos .get são leitura: use zabbix_api_get.")
    if method in ALWAYS_DENIED:
        raise ValueError(f"Método não permitido: {method}")
    deny = [p.strip() for p in os.getenv("ZABBIX_WRITE_DENY", DEFAULT_DENY).split(",") if p.strip()]
    for p in deny:
        if method.startswith(p):
            raise ValueError(f"Método bloqueado pela configuração (ZABBIX_WRITE_DENY): {method}")


def _path(cid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{8}", cid or ""):
        raise ValueError("ID de alteração inválido")
    return DIR / f"{cid}.json"


def _save(ch: dict) -> None:
    _path(ch["id"]).write_text(json.dumps(ch, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _audit(ch: dict, event: str) -> None:
    with AUDIT.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "evento": event, **ch},
                           ensure_ascii=False, default=str) + "\n")


def current_owner() -> str | None:
    """Usuário do Zabbix dono da proposta (definido pelo módulo do frontend; None no app standalone)."""
    return os.getenv("AGENT_USER_ID") or None


def load_owned(cid: str, owner: str | None) -> dict:
    ch = load(cid)
    if ch.get("owner") != owner:
        raise KeyError(f"Alteração {cid} não encontrada")
    return ch


def create(method: str, params: Any, summary: str) -> dict:
    if not writes_enabled():
        raise PermissionError("Alterações estão desabilitadas (ZABBIX_ALLOW_WRITE=false).")
    validate_method(method)
    ch = {"id": uuid.uuid4().hex[:8], "method": method, "params": params, "summary": summary,
          "status": "pendente", "created": time.time(), "result": None, "error": None,
          "owner": current_owner()}
    _save(ch)
    _audit(ch, "proposta")
    return ch


def load(cid: str) -> dict:
    p = _path(cid)
    if not p.exists():
        raise KeyError(f"Alteração {cid} não encontrada")
    ch = json.loads(p.read_text(encoding="utf-8"))
    if ch["status"] == "pendente" and time.time() - ch["created"] > ttl_seconds():
        ch["status"] = "expirada"
        _save(ch)
    return ch


def confirm(cid: str, owner: str | None = None, client=None) -> dict:
    """Executa a alteração (chamado apenas pelo servidor web, após clique do usuário)."""
    from zabbix_client import get_write_client
    with _lock:
        ch = load_owned(cid, owner)
        if ch["status"] != "pendente":
            raise ValueError(f"Alteração {cid} não está pendente (status: {ch['status']})")
        validate_method(ch["method"])  # revalida com a configuração atual
        ch["status"] = "executando"
        _save(ch)
    try:
        ch["result"] = (client or get_write_client()).call(ch["method"], ch["params"])
        ch["status"] = "executada"
    except Exception as e:  # noqa: BLE001
        ch["error"] = str(e)
        ch["status"] = "falhou"
    ch["finished"] = time.time()
    _save(ch)
    _audit(ch, ch["status"])
    return ch


def recent(n: int = 50, owner: str | None = None) -> list[dict]:
    """Últimas alterações (estado mais recente de cada uma), a partir do audit.jsonl."""
    if not AUDIT.exists():
        return []
    latest: dict[str, dict] = {}
    for line in AUDIT.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("owner") != owner:
            continue
        latest.pop(e["id"], None)
        latest[e["id"]] = e
    rows = list(latest.values())[-n:][::-1]
    return [{"quando": e["ts"], "id": e["id"], "status": e["status"], "metodo": e["method"],
             "resumo": (e.get("summary") or "")[:160], "erro": (e.get("error") or "")[:200]} for e in rows]


def cancel(cid: str, owner: str | None = None) -> dict:
    with _lock:
        ch = load_owned(cid, owner)
        if ch["status"] != "pendente":
            raise ValueError(f"Alteração {cid} não está pendente (status: {ch['status']})")
        ch["status"] = "cancelada"
        _save(ch)
    _audit(ch, "cancelada")
    return ch
