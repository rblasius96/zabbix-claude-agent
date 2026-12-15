"""Cliente Zabbix com dois backends (API JSON-RPC ou banco de dados) e a mesma interface.

Todas as operações são SOMENTE LEITURA.
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

SEVERITY = {0: "Não classificada", 1: "Informação", 2: "Atenção", 3: "Média", 4: "Alta", 5: "Desastre"}


def _ts(clock: Any) -> str:
    try:
        return datetime.fromtimestamp(int(clock)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(clock)


# =====================================================================
# Backend API
# =====================================================================
class ZabbixAPI:
    def __init__(self, token: str | None = None) -> None:
        self.url = os.getenv("ZABBIX_URL", "").strip()
        if not self.url:
            raise RuntimeError("ZABBIX_URL não configurada no .env")
        if not self.url.endswith("api_jsonrpc.php"):
            self.url = self.url.rstrip("/") + "/api_jsonrpc.php"
        self.verify = os.getenv("ZABBIX_VERIFY_SSL", "true").lower() != "false"
        self.session = requests.Session()
        self.session.headers["Content-Type"] = "application/json-rpc"
        self._id = 0
        self.version = self._call("apiinfo.version", {}, auth=False)
        self.major = tuple(int(x) for x in self.version.split(".")[:2])
        self.token = token or os.getenv("ZABBIX_TOKEN", "").strip() or None
        if not self.token:
            user = os.getenv("ZABBIX_USER", "")
            pwd = os.getenv("ZABBIX_PASSWORD", "")
            key = "username" if self.major >= (5, 4) else "user"
            self.token = self._call("user.login", {key: user, "password": pwd}, auth=False)

    def _call(self, method: str, params: Any, auth: bool = True) -> Any:
        self._id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params, "id": self._id}
        headers = {}
        if auth:
            if self.major >= (6, 4):
                headers["Authorization"] = f"Bearer {self.token}"
            else:
                body["auth"] = self.token
        r = self.session.post(self.url, json=body, headers=headers, verify=self.verify, timeout=60)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            e = data["error"]
            raise RuntimeError(f"Zabbix API {method}: {e.get('message')} {e.get('data')}")
        return data["result"]

    def call(self, method: str, params: Any) -> Any:
        """Chamada genérica à API (usada pela leitura genérica e pelas alterações confirmadas)."""
        return self._call(method, params)

    # -----------------------------------------------------------------
    def _hostids(self, host: str | None) -> list[str] | None:
        if not host:
            return None
        res = self._call("host.get", {"output": ["hostid"], "search": {"host": host, "name": host},
                                      "searchByAny": True, "limit": 50})
        return [h["hostid"] for h in res] or ["-1"]

    def get_problems(self, min_severity: int = 0, host: str | None = None, limit: int = 100) -> list[dict]:
        params: dict[str, Any] = {
            "output": ["eventid", "objectid", "clock", "name", "severity", "acknowledged", "suppressed"],
            "severities": list(range(min_severity, 6)),
            "recent": False, "sortfield": ["eventid"], "sortorder": "DESC", "limit": limit,
        }
        hostids = self._hostids(host)
        if hostids:
            params["hostids"] = hostids
        probs = self._call("problem.get", params)
        # Mapear host pelo trigger
        trig_ids = list({p["objectid"] for p in probs})
        hosts_by_trigger: dict[str, str] = {}
        if trig_ids:
            trigs = self._call("trigger.get", {"triggerids": trig_ids, "output": ["triggerid"],
                                               "selectHosts": ["name"], "preservekeys": True})
            hosts_by_trigger = {tid: ", ".join(h["name"] for h in t["hosts"]) for tid, t in trigs.items()}
        return [{
            "eventid": p["eventid"], "host": hosts_by_trigger.get(p["objectid"], "?"),
            "problema": p["name"], "severidade": SEVERITY.get(int(p["severity"])),
            "severity": int(p["severity"]), "inicio": _ts(p["clock"]),
            "reconhecido": p["acknowledged"] == "1",
        } for p in probs]

    def get_hosts(self, search: str | None = None, group: str | None = None, limit: int = 200) -> list[dict]:
        params: dict[str, Any] = {
            "output": ["hostid", "host", "name", "status", "maintenance_status"],
            "selectInterfaces": ["ip", "dns", "type", "available"],
            "selectGroups" if self.major < (6, 2) else "selectHostGroups": ["name"],
            "limit": limit,
        }
        if search:
            params["search"] = {"host": search, "name": search}
            params["searchByAny"] = True
        if group:
            g = self._call("hostgroup.get", {"output": ["groupid"], "search": {"name": group}})
            params["groupids"] = [x["groupid"] for x in g] or ["-1"]
        res = self._call("host.get", params)
        out = []
        for h in res:
            groups = h.get("hostgroups") or h.get("groups") or []
            out.append({
                "hostid": h["hostid"], "host": h["host"], "nome": h["name"],
                "ativo": h["status"] == "0", "em_manutencao": h.get("maintenance_status") == "1",
                "grupos": [g["name"] for g in groups],
                "interfaces": [i.get("ip") or i.get("dns") for i in h.get("interfaces", [])],
            })
        return out

    def get_unavailable_hosts(self) -> list[dict]:
        res = self._call("host.get", {
            "output": ["hostid", "host", "name"], "filter": {"status": 0},
            "selectInterfaces": ["ip", "dns", "type", "available", "error"]})
        tipos = {"1": "Agent", "2": "SNMP", "3": "IPMI", "4": "JMX"}
        out = []
        for h in res:
            bad = [i for i in h.get("interfaces", []) if str(i.get("available")) == "2"]
            if bad:
                out.append({"host": h["name"], "interface": ", ".join(
                    f"{tipos.get(str(i['type']), i['type'])} {i.get('ip') or i.get('dns')}" for i in bad),
                    "erro": "; ".join(i.get("error", "") for i in bad if i.get("error"))})
        return out

    def get_host_groups(self) -> list[dict]:
        res = self._call("hostgroup.get", {"output": ["groupid", "name"], "sortfield": "name"})
        return [{"groupid": g["groupid"], "nome": g["name"]} for g in res]

    def get_items(self, host: str, search: str | None = None, limit: int = 100) -> list[dict]:
        params: dict[str, Any] = {
            "output": ["itemid", "name", "key_", "lastvalue", "lastclock", "units", "value_type", "state"],
            "hostids": self._hostids(host), "monitored": True, "sortfield": "name", "limit": limit,
        }
        if search:
            params["search"] = {"name": search, "key_": search}
            params["searchByAny"] = True
        res = self._call("item.get", params)
        return [{
            "itemid": i["itemid"], "nome": i["name"], "chave": i["key_"],
            "ultimo_valor": f"{i['lastvalue']} {i['units']}".strip(),
            "coletado_em": _ts(i["lastclock"]) if i["lastclock"] != "0" else None,
            "value_type": int(i["value_type"]), "nao_suportado": i["state"] == "1",
        } for i in res]

    def get_history(self, itemid: str, hours: float = 1, limit: int = 500) -> list[dict]:
        it = self._call("item.get", {"itemids": [itemid], "output": ["value_type"]})
        if not it:
            raise RuntimeError(f"Item {itemid} não encontrado")
        res = self._call("history.get", {
            "itemids": [itemid], "history": int(it[0]["value_type"]),
            "time_from": int(time.time() - hours * 3600), "sortfield": "clock",
            "sortorder": "DESC", "limit": limit, "output": "extend",
        })
        return [{"data": _ts(h["clock"]), "valor": h["value"]} for h in res]

    def get_events(self, hours: float = 24, host: str | None = None, min_severity: int = 0,
                   limit: int = 200) -> list[dict]:
        params: dict[str, Any] = {
            "output": ["eventid", "clock", "name", "severity", "value", "r_eventid"],
            "source": 0, "object": 0, "time_from": int(time.time() - hours * 3600),
            "severities": list(range(min_severity, 6)), "selectHosts": ["name"],
            "sortfield": ["clock"], "sortorder": "DESC", "limit": limit,
        }
        hostids = self._hostids(host)
        if hostids:
            params["hostids"] = hostids
        res = self._call("event.get", params)
        return [{
            "eventid": e["eventid"], "data": _ts(e["clock"]),
            "host": ", ".join(h["name"] for h in e.get("hosts", [])),
            "evento": e["name"], "tipo": "PROBLEMA" if e["value"] == "1" else "RESOLVIDO",
            "severidade": SEVERITY.get(int(e["severity"])),
        } for e in res]

    def get_triggers(self, host: str, only_problems: bool = False) -> list[dict]:
        params: dict[str, Any] = {
            "hostids": self._hostids(host), "output": ["triggerid", "description", "priority", "value",
                                                       "status", "lastchange"],
            "expandDescription": True, "expandExpression": True, "selectFunctions": "extend",
            "sortfield": "priority", "sortorder": "DESC",
        }
        if only_problems:
            params["filter"] = {"value": 1}
        res = self._call("trigger.get", params)
        return [{
            "triggerid": t["triggerid"], "descricao": t["description"],
            "severidade": SEVERITY.get(int(t["priority"])), "em_problema": t["value"] == "1",
            "habilitada": t["status"] == "0", "ultima_mudanca": _ts(t["lastchange"]),
        } for t in res]


# =====================================================================
# Backend Banco de Dados (MySQL/MariaDB ou PostgreSQL)
# =====================================================================
HISTORY_TABLES = {0: "history", 1: "history_str", 2: "history_log", 3: "history_uint", 4: "history_text"}


class ZabbixDB:
    def __init__(self) -> None:
        self.kind = os.getenv("ZABBIX_DB_TYPE", "mysql").lower()
        cfg = dict(
            host=os.getenv("ZABBIX_DB_HOST", "127.0.0.1"),
            port=int(os.getenv("ZABBIX_DB_PORT", "3306" if self.kind == "mysql" else "5432")),
            user=os.getenv("ZABBIX_DB_USER", "zabbix"),
            password=os.getenv("ZABBIX_DB_PASSWORD", ""),
        )
        dbname = os.getenv("ZABBIX_DB_NAME", "zabbix")
        if self.kind == "mysql":
            import pymysql
            self.conn = pymysql.connect(database=dbname, cursorclass=pymysql.cursors.DictCursor,
                                        autocommit=True, connect_timeout=15, **cfg)
        elif self.kind in ("postgresql", "postgres", "pgsql"):
            import psycopg
            from psycopg.rows import dict_row
            self.conn = psycopg.connect(dbname=dbname, row_factory=dict_row, autocommit=True,
                                        connect_timeout=15, **cfg)
            self.conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        else:
            raise RuntimeError(f"ZABBIX_DB_TYPE inválido: {self.kind}")
        self.version = "db"

    def _q(self, sql: str, params: tuple = ()) -> list[dict]:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params)
            return list(cur.fetchall())
        finally:
            cur.close()

    @staticmethod
    def _like(s: str) -> str:
        return f"%{s}%"

    def get_problems(self, min_severity: int = 0, host: str | None = None, limit: int = 100) -> list[dict]:
        sql = """
            SELECT p.eventid, p.clock, p.name, p.severity, p.acknowledged, h.name AS host
            FROM problem p
            JOIN triggers t ON t.triggerid = p.objectid
            JOIN functions f ON f.triggerid = t.triggerid
            JOIN items i ON i.itemid = f.itemid
            JOIN hosts h ON h.hostid = i.hostid
            WHERE p.source = 0 AND p.object = 0 AND p.r_eventid IS NULL AND p.severity >= %s
        """
        params: list[Any] = [min_severity]
        if host:
            sql += " AND (h.host LIKE %s OR h.name LIKE %s)"
            params += [self._like(host)] * 2
        sql += " GROUP BY p.eventid, p.clock, p.name, p.severity, p.acknowledged, h.name" \
               " ORDER BY p.eventid DESC LIMIT %s"
        params.append(limit)
        return [{
            "eventid": str(r["eventid"]), "host": r["host"], "problema": r["name"],
            "severidade": SEVERITY.get(int(r["severity"])), "severity": int(r["severity"]),
            "inicio": _ts(r["clock"]), "reconhecido": int(r["acknowledged"]) == 1,
        } for r in self._q(sql, tuple(params))]

    def get_hosts(self, search: str | None = None, group: str | None = None, limit: int = 200) -> list[dict]:
        sql = """
            SELECT h.hostid, h.host, h.name, h.status, h.maintenance_status
            FROM hosts h
            WHERE h.status IN (0,1) AND h.flags IN (0,4)
        """
        params: list[Any] = []
        if search:
            sql += " AND (h.host LIKE %s OR h.name LIKE %s)"
            params += [self._like(search)] * 2
        if group:
            sql += """ AND h.hostid IN (SELECT hg.hostid FROM hosts_groups hg
                       JOIN hstgrp g ON g.groupid = hg.groupid WHERE g.name LIKE %s)"""
            params.append(self._like(group))
        sql += " ORDER BY h.name LIMIT %s"
        params.append(limit)
        hosts = self._q(sql, tuple(params))
        out = []
        for h in hosts:
            groups = self._q("SELECT g.name FROM hosts_groups hg JOIN hstgrp g ON g.groupid=hg.groupid "
                             "WHERE hg.hostid=%s", (h["hostid"],))
            ifs = self._q("SELECT ip, dns FROM interface WHERE hostid=%s", (h["hostid"],))
            out.append({
                "hostid": str(h["hostid"]), "host": h["host"], "nome": h["name"],
                "ativo": int(h["status"]) == 0, "em_manutencao": int(h["maintenance_status"]) == 1,
                "grupos": [g["name"] for g in groups], "interfaces": [i["ip"] or i["dns"] for i in ifs],
            })
        return out

    def get_unavailable_hosts(self) -> list[dict]:
        rows = self._q("""
            SELECT h.name AS host, i.type, i.ip, i.dns, i.error
            FROM interface i JOIN hosts h ON h.hostid = i.hostid
            WHERE h.status = 0 AND h.flags IN (0,4) AND i.available = 2
            ORDER BY h.name""")
        tipos = {1: "Agent", 2: "SNMP", 3: "IPMI", 4: "JMX"}
        return [{"host": r["host"], "interface": f"{tipos.get(int(r['type']), r['type'])} {r['ip'] or r['dns']}",
                 "erro": r["error"]} for r in rows]

    def get_host_groups(self) -> list[dict]:
        return [{"groupid": str(r["groupid"]), "nome": r["name"]}
                for r in self._q("SELECT groupid, name FROM hstgrp ORDER BY name")]

    def _last_value(self, itemid: int, value_type: int) -> tuple[Any, Any]:
        table = HISTORY_TABLES.get(value_type)
        if not table:
            return None, None
        rows = self._q(f"SELECT clock, value FROM {table} WHERE itemid=%s AND clock > %s "
                       f"ORDER BY clock DESC LIMIT 1", (itemid, int(time.time()) - 86400 * 7))
        return (rows[0]["value"], rows[0]["clock"]) if rows else (None, None)

    def get_items(self, host: str, search: str | None = None, limit: int = 100) -> list[dict]:
        sql = """
            SELECT i.itemid, i.name, i.key_, i.units, i.value_type
            FROM items i JOIN hosts h ON h.hostid = i.hostid
            WHERE (h.host LIKE %s OR h.name LIKE %s) AND i.status = 0 AND i.flags IN (0,4)
        """
        params: list[Any] = [self._like(host)] * 2
        if search:
            sql += " AND (i.name LIKE %s OR i.key_ LIKE %s)"
            params += [self._like(search)] * 2
        sql += " ORDER BY i.name LIMIT %s"
        params.append(limit)
        out = []
        for i in self._q(sql, tuple(params)):
            val, clock = self._last_value(i["itemid"], int(i["value_type"]))
            out.append({
                "itemid": str(i["itemid"]), "nome": i["name"], "chave": i["key_"],
                "ultimo_valor": f"{val} {i['units']}".strip() if val is not None else None,
                "coletado_em": _ts(clock) if clock else None, "value_type": int(i["value_type"]),
            })
        return out

    def get_history(self, itemid: str, hours: float = 1, limit: int = 500) -> list[dict]:
        it = self._q("SELECT value_type FROM items WHERE itemid=%s", (int(itemid),))
        if not it:
            raise RuntimeError(f"Item {itemid} não encontrado")
        table = HISTORY_TABLES[int(it[0]["value_type"])]
        rows = self._q(f"SELECT clock, value FROM {table} WHERE itemid=%s AND clock >= %s "
                       f"ORDER BY clock DESC LIMIT %s",
                       (int(itemid), int(time.time() - hours * 3600), limit))
        return [{"data": _ts(r["clock"]), "valor": r["value"]} for r in rows]

    def get_events(self, hours: float = 24, host: str | None = None, min_severity: int = 0,
                   limit: int = 200) -> list[dict]:
        sql = """
            SELECT e.eventid, e.clock, e.name, e.severity, e.value,
                   MIN(h.name) AS host
            FROM events e
            JOIN triggers t ON t.triggerid = e.objectid
            JOIN functions f ON f.triggerid = t.triggerid
            JOIN items i ON i.itemid = f.itemid
            JOIN hosts h ON h.hostid = i.hostid
            WHERE e.source = 0 AND e.object = 0 AND e.clock >= %s AND t.priority >= %s
        """
        params: list[Any] = [int(time.time() - hours * 3600), min_severity]
        if host:
            sql += " AND (h.host LIKE %s OR h.name LIKE %s)"
            params += [self._like(host)] * 2
        sql += " GROUP BY e.eventid, e.clock, e.name, e.severity, e.value ORDER BY e.clock DESC LIMIT %s"
        params.append(limit)
        return [{
            "eventid": str(r["eventid"]), "data": _ts(r["clock"]), "host": r["host"],
            "evento": r["name"], "tipo": "PROBLEMA" if int(r["value"]) == 1 else "RESOLVIDO",
            "severidade": SEVERITY.get(int(r["severity"])),
        } for r in self._q(sql, tuple(params))]

    def get_triggers(self, host: str, only_problems: bool = False) -> list[dict]:
        sql = """
            SELECT DISTINCT t.triggerid, t.description, t.priority, t.value, t.status, t.lastchange
            FROM triggers t
            JOIN functions f ON f.triggerid = t.triggerid
            JOIN items i ON i.itemid = f.itemid
            JOIN hosts h ON h.hostid = i.hostid
            WHERE (h.host LIKE %s OR h.name LIKE %s)
        """
        params: list[Any] = [self._like(host)] * 2
        if only_problems:
            sql += " AND t.value = 1"
        sql += " ORDER BY t.priority DESC"
        return [{
            "triggerid": str(r["triggerid"]), "descricao": r["description"],
            "severidade": SEVERITY.get(int(r["priority"])), "em_problema": int(r["value"]) == 1,
            "habilitada": int(r["status"]) == 0, "ultima_mudanca": _ts(r["lastchange"]),
        } for r in self._q(sql, tuple(params))]


# =====================================================================
_client: ZabbixAPI | ZabbixDB | None = None


def get_client() -> ZabbixAPI | ZabbixDB:
    global _client
    if _client is None:
        mode = os.getenv("ZABBIX_MODE", "api").lower()
        _client = ZabbixDB() if mode == "db" else ZabbixAPI()
    return _client


_api_client: ZabbixAPI | None = None
_write_client: ZabbixAPI | None = None


def get_api_client() -> ZabbixAPI:
    """Cliente da API para leituras genéricas (mesmo no modo db, se ZABBIX_URL estiver configurada)."""
    global _api_client
    c = get_client() if os.getenv("ZABBIX_MODE", "api").lower() != "db" else None
    if isinstance(c, ZabbixAPI):
        return c
    if _api_client is None:
        _api_client = ZabbixAPI()
    return _api_client


def get_write_client() -> ZabbixAPI:
    """Cliente da API para alterações. Alterações são SEMPRE pela API (nunca direto no banco)."""
    global _write_client
    if _write_client is None:
        token = os.getenv("ZABBIX_WRITE_TOKEN", "").strip()
        _write_client = ZabbixAPI(token=token) if token else get_api_client()
    return _write_client
