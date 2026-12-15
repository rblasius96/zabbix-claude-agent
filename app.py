"""Interface web do agente Zabbix.

O "cérebro" é o Claude Code CLI (`claude -p`), autenticado com a sua conta Claude
(login via `claude` / assinatura) — não usa ANTHROPIC_API_KEY. As ferramentas do
Zabbix chegam ao Claude através do servidor MCP local (mcp_server.py).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

import changes

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")

CLAUDE_BIN = os.getenv("CLAUDE_BIN", "").strip() or shutil.which("claude") or "claude"
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "").strip()
CLAUDE_TIMEOUT = int(os.getenv("CLAUDE_TIMEOUT", "300"))
MODELS = {"haiku", "sonnet", "opus"}
EFFORTS = {"low", "medium", "high"}

MCP_CONFIG = BASE / "mcp.json"
MCP_CONFIG.write_text(json.dumps({
    "mcpServers": {
        "zabbix": {
            "command": sys.executable,
            "args": [str(BASE / "mcp_server.py")],
            "cwd": str(BASE),
        }
    }
}, indent=2), encoding="utf-8")

# Prompt de sistema PRÓPRIO (substitui o do Claude Code): ~3 mil tokens a menos por chamada ao modelo.
SYSTEM_PROMPT = """Você é um analista de monitoramento (NOC/SRE) com acesso ao Zabbix da empresa
através das ferramentas mcp__zabbix__*. Regras:
- Sempre consulte o Zabbix com as ferramentas antes de afirmar algo sobre o ambiente; nunca invente dados.
- Responda em português do Brasil, de forma objetiva, usando Markdown (tabelas quando houver listas).
- Ao analisar problemas, priorize por severidade, aponte a provável causa e sugira próximos passos.
- Para métricas, use get_items para achar o itemid e get_history para tendência.
- Use zabbix_api_get para qualquer outra leitura da API (templates, manutenções, macros, ações etc.).
- Para contagens e rankings ("quantos", "top N", "por grupo/host/severidade") use SEMPRE count_by,
  nunca liste tudo para contar.
- Economia: filtre na consulta (host, search, min_severity, limit, "output" só com os campos
  necessários) em vez de trazer tudo. Não repita consultas cujo resultado já está na conversa.
  As ferramentas devolvem tabelas "col|col"; respostas marcadas [TRUNCADO] pedem filtros melhores.

ALTERAÇÕES (criar, alterar, excluir):
- Use propose_change. Ela NÃO executa: cria uma proposta que o usuário confirma na tela com um botão.
- Antes de propor, consulte o estado atual e obtenha os IDs corretos (nunca chute IDs).
  Confira a versão com zabbix_info e use os parâmetros corretos da API dessa versão.
- Uma proposta por ação, com summary claro: o que muda, em qual objeto e o impacto. Para exclusões,
  liste exatamente o que será removido.
- Se o pedido for ambíguo ou afetar muitos objetos, pergunte antes de propor.
- Depois de propor, diga ao usuário que a alteração aguarda confirmação e NÃO afirme que ela foi feita.
- Mensagens iniciadas por [Sistema] trazem o resultado de alterações confirmadas/canceladas pelo usuário.
  Se uma alteração FALHOU, leia o erro da API, corrija os parâmetros (consulte a documentação da versão
  em uso e o estado atual se precisar) e proponha de novo, explicando o que mudou."""

CONCISE = """
MODO RESUMIDO ATIVO: responda no máximo em ~10 linhas ou uma tabela curta, sem introduções nem
repetições. Faça o mínimo de consultas necessárias."""

app = FastAPI(title="Agente Zabbix + Claude")
RUNNING: dict[str, subprocess.Popen] = {}

# A página não tem login: só aceita requisições endereçadas a nomes conhecidos (bloqueia DNS rebinding)
# e, em POST, vindas da própria interface (bloqueia CSRF).
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
ALLOWED_HOSTS = ["127.0.0.1", "localhost"] + [
    h.strip() for h in os.getenv("WEB_ALLOWED_HOSTS", "").split(",") if h.strip()]
if WEB_HOST not in ("0.0.0.0", "::"):
    ALLOWED_HOSTS.append(WEB_HOST)


@app.middleware("http")
async def same_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None:
        if urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Origem não permitida"}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


class ChatIn(BaseModel):
    message: str
    session_id: str | None = None
    model: str | None = None
    effort: str | None = None
    concise: bool = False
    req_id: str | None = None


def _pending_id(content) -> str | None:
    """Extrai o pending_id do resultado da ferramenta propose_change."""
    texts = [content] if isinstance(content, str) else [
        c.get("text", "") for c in (content or []) if isinstance(c, dict)]
    for txt in texts:
        for _ in range(3):  # o MCP 2.x embrulha o retorno em {"result": "<json>"}
            try:
                data = json.loads(txt)
            except (TypeError, ValueError):
                break
            if not isinstance(data, dict):
                break
            if data.get("pending_id"):
                return str(data["pending_id"])
            if isinstance(data.get("result"), str):
                txt = data["result"]
                continue
            break
    return None


def _public(ch: dict) -> dict:
    return {k: ch.get(k) for k in ("id", "method", "params", "summary", "status", "result", "error")}


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _build_cmd(body: ChatIn) -> list[str]:
    cmd = [
        CLAUDE_BIN, "-p",
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--mcp-config", str(MCP_CONFIG), "--strict-mcp-config",
        "--tools", "",                       # sem ferramentas internas (Bash, arquivos, web)
        "--allowedTools", "mcp__zabbix",     # só as ferramentas do Zabbix
        "--system-prompt", SYSTEM_PROMPT + (CONCISE if body.concise else ""),
        "--disable-slash-commands",          # não carrega lista de skills/comandos no contexto
        "--setting-sources", "",             # ignora CLAUDE.md/settings do usuário
    ]
    model = body.model if body.model in MODELS else CLAUDE_MODEL
    if model:
        cmd += ["--model", model]
    if body.effort in EFFORTS:
        cmd += ["--effort", body.effort]
    if body.session_id:
        cmd += ["--resume", body.session_id]
    return cmd


def _usage(ev: dict) -> dict:
    u = ev.get("usage") or {}
    return {
        "input": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        + u.get("cache_read_input_tokens", 0),
        "cached": u.get("cache_read_input_tokens", 0),
        "output": u.get("output_tokens", 0),
        "turns": ev.get("num_turns"),
        "duration_ms": ev.get("duration_ms"),
    }


def _run_claude(body: ChatIn, extra_env: dict[str, str] | None = None):
    env = os.environ.copy()
    if os.getenv("CLAUDE_USE_API_KEY", "false").lower() != "true":
        env.pop("ANTHROPIC_API_KEY", None)    # garante uso do login da conta, não de API key
    env.update(extra_env or {})
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.Popen(
            _build_cmd(body), cwd=str(BASE), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
    except FileNotFoundError:
        yield _sse({"type": "error", "text": f"Claude CLI não encontrado ({CLAUDE_BIN}). Instale o Claude Code."})
        return

    if body.req_id:
        RUNNING[body.req_id] = proc
    timer = threading.Timer(CLAUDE_TIMEOUT, proc.kill)
    timer.start()
    stderr_buf: list[str] = []
    threading.Thread(target=lambda: stderr_buf.extend(proc.stderr), daemon=True).start()
    finished = False
    try:
        proc.stdin.write(body.message)
        proc.stdin.close()
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                yield _sse({"type": "session", "session_id": ev.get("session_id"), "model": ev.get("model")})
            elif t == "stream_event":
                e = ev.get("event", {})
                if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                    yield _sse({"type": "delta", "text": e["delta"]["text"]})
            elif t == "assistant":
                for block in ev.get("message", {}).get("content", []):
                    if block.get("type") == "tool_use":
                        yield _sse({"type": "tool", "name": block.get("name", "").replace("mcp__zabbix__", ""),
                                    "input": block.get("input", {})})
            elif t == "user":
                for block in ev.get("message", {}).get("content", []) or []:
                    if not (isinstance(block, dict) and block.get("type") == "tool_result"):
                        continue
                    if block.get("is_error"):
                        yield _sse({"type": "tool_error", "text": str(block.get("content"))[:500]})
                    pid = _pending_id(block.get("content"))
                    if pid:
                        try:
                            ch = changes.load(pid)
                            yield _sse({"type": "pending", "change": _public(ch)})
                        except Exception:  # noqa: BLE001
                            pass
            elif t == "result":
                finished = True
                yield _sse({"type": "done", "session_id": ev.get("session_id"), "is_error": ev.get("is_error"),
                            "result": ev.get("result"), "usage": _usage(ev)})
        proc.wait(timeout=10)
        if not finished:
            if body.req_id and body.req_id not in RUNNING:
                yield _sse({"type": "stopped"})
            elif proc.returncode not in (0, None):
                err = "".join(stderr_buf).strip()[-1500:]
                yield _sse({"type": "error", "text": err or f"Claude CLI terminou com código {proc.returncode}"})
    finally:
        timer.cancel()
        if body.req_id:
            RUNNING.pop(body.req_id, None)
        if proc.poll() is None:
            proc.kill()


@app.post("/api/chat")
def chat(body: ChatIn):
    if not body.message.strip():
        raise HTTPException(400, "Mensagem vazia")
    return StreamingResponse(_run_claude(body), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/{req_id}/stop")
def stop(req_id: str):
    proc = RUNNING.pop(req_id, None)
    if proc and proc.poll() is None:
        proc.kill()
        return {"stopped": True}
    return {"stopped": False}


# ---------------------------------------------------------------------
# Consultas rápidas: direto no Zabbix, SEM IA (0 tokens)
# ---------------------------------------------------------------------
def _quick(name: str, p: dict, client=None, owner: str | None = None):
    from zabbix_client import get_client
    c = client or get_client()
    sev = int(p.get("min_severity", 2))
    if name == "problems":
        rows = c.get_problems(min_severity=sev, host=p.get("host") or None, limit=3000)
        return [{k: r[k] for k in ("severidade", "host", "problema", "inicio", "reconhecido")} for r in rows]
    if name == "unavailable":
        return c.get_unavailable_hosts()
    if name == "maintenance":
        return [{"host": h["nome"], "grupos": ", ".join(h["grupos"])}
                for h in c.get_hosts(search=p.get("host") or None, limit=5000) if h["em_manutencao"]]
    if name == "events":
        return [{k: r[k] for k in ("data", "tipo", "severidade", "host", "evento")}
                for r in c.get_events(hours=float(p.get("hours", 24)), host=p.get("host") or None,
                                      min_severity=sev, limit=3000)]
    if name == "hosts":
        return [{"host": h["nome"], "ativo": h["ativo"], "manutencao": h["em_manutencao"],
                 "interfaces": ", ".join(filter(None, h["interfaces"])), "grupos": ", ".join(h["grupos"])}
                for h in c.get_hosts(search=p.get("host") or None, limit=1000)]
    if name == "changes":
        return changes.recent(100, owner)
    raise HTTPException(404, "Consulta desconhecida")


@app.get("/api/quick/{name}")
def quick(name: str, min_severity: int = 2, host: str = "", hours: float = 24):
    if not re.fullmatch(r"[a-z]+", name):
        raise HTTPException(400, "nome inválido")
    try:
        rows = _quick(name, {"min_severity": min_severity, "host": host, "hours": hours})
        return {"ok": True, "rows": rows}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------
@app.post("/api/changes/{cid}/confirm")
def confirm_change(cid: str):
    try:
        return _public(changes.confirm(cid))
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/changes/{cid}/cancel")
def cancel_change(cid: str):
    try:
        return _public(changes.cancel(cid))
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/changes/{cid}")
def get_change(cid: str):
    try:
        return _public(changes.load(cid))
    except (KeyError, ValueError) as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/status")
def status():
    from zabbix_client import get_client
    out = {"claude_bin": CLAUDE_BIN, "zabbix_mode": os.getenv("ZABBIX_MODE", "api"),
           "write_enabled": changes.writes_enabled(), "default_model": CLAUDE_MODEL or "padrão"}
    try:
        out["claude_version"] = subprocess.run([CLAUDE_BIN, "--version"], capture_output=True, text=True,
                                               timeout=20).stdout.strip()
    except Exception as e:  # noqa: BLE001
        out["claude_error"] = str(e)
    try:
        out["zabbix_version"] = get_client().version
    except Exception as e:  # noqa: BLE001
        out["zabbix_error"] = str(e)
    return out


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=WEB_HOST, port=int(os.getenv("WEB_PORT", "8000")))
