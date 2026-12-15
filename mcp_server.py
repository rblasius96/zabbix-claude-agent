"""Servidor MCP (stdio) que expõe o Zabbix como ferramentas para o Claude Code."""
from __future__ import annotations

import json
import os

try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from zabbix_client import get_client

mcp = _Server("zabbix")


MAX_CHARS = int(os.getenv("TOOL_MAX_CHARS", "15000"))  # teto por resposta de ferramenta (~4k tokens)


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "sim" if v else "não"
    if isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v):
        return ",".join(map(str, v))
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, default=str, separators=(",", ":"))
    return str(v).replace("|", "/").replace("\n", " ")


def _out(data) -> str:
    """Formato compacto para economizar tokens: listas de objetos viram tabela 'col|col' (~45% menor
    que JSON); o resto vira JSON sem espaços. Respostas muito grandes são truncadas com aviso."""
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        cols: list[str] = []
        for r in data:
            cols += [k for k in r if k not in cols]
        lines = ["|".join(cols)] + ["|".join(_cell(r.get(c)) for c in cols) for r in data]
        text = f"{len(data)} linhas, colunas separadas por |\n" + "\n".join(lines)
    else:
        text = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(text) > MAX_CHARS:
        cut = text.rfind("\n", 0, MAX_CHARS)
        text = text[: cut if cut > 0 else MAX_CHARS] + (
            f"\n[TRUNCADO: resposta com {len(text):,} caracteres. Refine com filtros (host, search, "
            f"min_severity) ou use limit menor / 'output' com menos campos.]")
    return text


def _safe(fn, *args) -> str:
    """Executa a consulta e devolve o erro real (ex.: credencial/URL) em vez de uma falha genérica."""
    try:
        return _out(fn(*args))
    except Exception as e:  # noqa: BLE001
        return _out({"erro": f"{type(e).__name__}: {e}"})


@mcp.tool()
def zabbix_info() -> str:
    """Retorna o modo de conexão (api/db) e a versão do Zabbix."""
    return _safe(lambda: {"modo": type(get_client()).__name__, "versao": get_client().version})


@mcp.tool()
def get_problems(min_severity: int = 0, host: str | None = None, limit: int = 50) -> str:
    """Lista problemas ATIVOS. min_severity: 0=Não classificada,1=Info,2=Atenção,3=Média,4=Alta,5=Desastre.
    host: filtro parcial pelo nome do host."""
    return _safe(lambda: get_client().get_problems(min_severity, host, limit))


@mcp.tool()
def get_hosts(search: str | None = None, group: str | None = None, limit: int = 100) -> str:
    """Lista hosts monitorados, com status, manutenção, grupos e interfaces. Filtros parciais por nome/grupo."""
    return _safe(lambda: get_client().get_hosts(search, group, limit))


@mcp.tool()
def get_host_groups() -> str:
    """Lista todos os grupos de hosts."""
    return _safe(lambda: get_client().get_host_groups())


@mcp.tool()
def get_items(host: str, search: str | None = None, limit: int = 50) -> str:
    """Lista itens (métricas) de um host com o último valor coletado. search filtra por nome ou chave
    (ex.: 'cpu', 'memory', 'vfs.fs', 'net.if')."""
    return _safe(lambda: get_client().get_items(host, search, limit))


@mcp.tool()
def get_history(itemid: str, hours: float = 1, limit: int = 120) -> str:
    """Histórico de valores de um item (use o itemid de get_items) nas últimas N horas."""
    return _safe(lambda: get_client().get_history(itemid, hours, limit))


@mcp.tool()
def get_events(hours: float = 24, host: str | None = None, min_severity: int = 0, limit: int = 100) -> str:
    """Eventos de trigger (problemas e resoluções) nas últimas N horas."""
    return _safe(lambda: get_client().get_events(hours, host, min_severity, limit))


@mcp.tool()
def get_triggers(host: str, only_problems: bool = False) -> str:
    """Triggers configuradas em um host e seu estado atual."""
    return _safe(lambda: get_client().get_triggers(host, only_problems))


@mcp.tool()
def count_by(source: str = "problems", group_by: str = "host", min_severity: int = 0, hours: float = 24,
             host: str | None = None, top: int = 20) -> str:
    """Contagens/rankings agregados SEM trazer as listas (muito mais barato). Use para "quantos",
    "top N", "por grupo", "por severidade".
    source: problems (ativos agora) | events (eventos de PROBLEMA nas últimas `hours` horas).
    group_by: host | severidade | problema | grupo."""
    from collections import Counter

    def run():
        c = get_client()
        if source == "events":
            rows = [r for r in c.get_events(hours, host, min_severity, 20000) if r["tipo"] == "PROBLEMA"]
        else:
            rows = c.get_problems(min_severity, host, 20000)
        key = {"host": "host", "severidade": "severidade", "problema": "problema" if source != "events" else "evento"}
        cnt: Counter = Counter()
        if group_by == "grupo":
            groups = {h["nome"]: h["grupos"] for h in c.get_hosts(limit=20000)}
            for r in rows:
                for hn in str(r.get("host", "")).split(", "):
                    for g in groups.get(hn, ["(sem grupo)"]):
                        cnt[g] += 1
        else:
            k = key.get(group_by, "host")
            cnt.update(str(r.get(k)) for r in rows)
        return {"total": len(rows), "distintos": len(cnt), "top": [
            {"chave": k, "qtd": v} for k, v in cnt.most_common(top)]}
    return _safe(run)


# ---------------------------------------------------------------------
# Leitura genérica e alterações
# ---------------------------------------------------------------------
@mcp.tool()
def zabbix_api_get(method: str, params: dict | None = None) -> str:
    """Leitura genérica em QUALQUER método .get da API do Zabbix (ex.: template.get, maintenance.get,
    hostinterface.get, usermacro.get, action.get, proxy.get). Use para descobrir IDs e o estado atual
    antes de propor alterações. Limite os resultados com "output" e "limit"."""
    if not method.endswith(".get"):
        return _out({"erro": "Somente métodos .get. Para alterar use propose_change."})
    from zabbix_client import get_api_client
    return _safe(lambda: get_api_client().call(method, params or {}))


@mcp.tool()
def propose_change(method: str, params: dict | list, summary: str) -> str:
    """Propõe uma ALTERAÇÃO no Zabbix (criar, alterar ou excluir) via API, ex.: host.create, host.update,
    host.delete, item.update, trigger.update, maintenance.create, event.acknowledge, hostgroup.create,
    template.massadd, usermacro.create.
    - method: método da API do Zabbix; params: parâmetros exatamente como a API espera
      (ex.: host.delete recebe uma lista de IDs: ["10105"]).
    - summary: descrição clara em português do que será feito e do impacto (o usuário lerá isto).
    Armadilhas comuns da API:
      * triggerprototype.create / graphprototype.create NÃO aceitam ruleid/discoveryRuleid: a regra LLD é
        deduzida dos protótipos de item usados na expressão (/template/chave[{#MACRO}]).
      * itemprototype.create exige "ruleid" e "hostid"; hostprototype.create exige "ruleid".
      * Em create, não envie IDs do próprio objeto nem campos somente leitura (ex.: flags, templateid, state).
      * *.delete recebe uma lista simples de IDs, não objetos.
    NÃO executa nada: cria uma proposta que o usuário precisa CONFIRMAR na interface.
    Não chame de novo para a mesma alteração; aguarde a confirmação do usuário."""
    import changes
    try:
        ch = changes.create(method, params, summary)
    except Exception as e:  # noqa: BLE001
        return _out({"erro": str(e)})
    return _out({"pending_id": ch["id"], "status": "aguardando_confirmacao_do_usuario",
                 "mensagem": "Proposta registrada. O usuário verá um botão para confirmar ou cancelar."})


@mcp.tool()
def get_change_status(change_id: str) -> str:
    """Consulta o status de uma alteração proposta (pendente, executada, falhou, cancelada, expirada)
    e o resultado retornado pelo Zabbix."""
    import changes
    return _safe(lambda: changes.load_owned(change_id, changes.current_owner()))


if __name__ == "__main__":
    mcp.run()
