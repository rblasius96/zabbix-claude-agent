<div align="center">

# Agente Zabbix + Claude

**Pergunte ao seu Zabbix em português. O Claude consulta, analisa e propõe; você confirma.**

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Zabbix](https://img.shields.io/badge/Zabbix-5.0_a_7.x-D40000)
![MCP](https://img.shields.io/badge/MCP-server-d97757)
![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green)

[Telas](#telas) · [Como funciona](#como-funciona) · [Instalação](#instalação) · [Segurança](#segurança)

<img src="docs/analise.png" alt="Análise do problema mais grave, com causa provável e próximos passos" width="900">

</div>

Interface web de chat em que o Claude consulta o Zabbix (via **API JSON-RPC** ou **banco de dados**) para responder perguntas sobre o ambiente monitorado. Usa o Claude Code CLI, **sem API key**.

- 🔎 **Diagnóstico em linguagem natural:** problemas, hosts, métricas, histórico e eventos
- ✋ **Alterações só com a sua confirmação**, com os parâmetros exatos na tela e log de auditoria
- ⚡ **Consultas rápidas sem IA** (0 tokens) e exportação em CSV
- 📉 **Enxuto:** −82% de tokens de entrada na medição descrita [abaixo](#economia-de-tokens)

## Telas

> As imagens usam um ambiente de demonstração com hosts e problemas **fictícios**.

### Alteração com confirmação
O Claude monta a chamada e para. Nada é executado até você clicar em **Confirmar e executar**.

<img src="docs/confirmacao.png" alt="Cartão de confirmação de uma manutenção, com os parâmetros da API" width="900">

| Consultas rápidas (sem IA) | Tela inicial |
|:---:|:---:|
| <img src="docs/consulta-rapida.png" alt="Tabela de problemas ativos por severidade"> | <img src="docs/inicio.png" alt="Tela inicial com sugestões de perguntas"> |

## Como funciona

```mermaid
flowchart LR
    N[Navegador] --> A["FastAPI<br>app.py"]
    A --> C["Claude Code CLI<br>claude -p"]
    C -- MCP stdio --> M[mcp_server.py]
    M --> Z[zabbix_client.py]
    Z --> API[(API do Zabbix)]
    Z --> DB[(MySQL / PostgreSQL)]
    A -- "executa após confirmação" --> API
```

- **Claude sem API:** o backend executa o `claude` CLI em modo headless (`-p --output-format stream-json`). Ele usa o login da sua conta Claude (Pro/Max/Team/Enterprise). A variável `ANTHROPIC_API_KEY` é removida do ambiente do processo de propósito.
- O Claude recebe **apenas** as ferramentas do Zabbix (`--tools ""` + `--allowedTools mcp__zabbix`): não executa comandos nem acessa arquivos ou a web.
- As ferramentas de consulta são **somente leitura**; `propose_change` apenas registra uma proposta.
- As conversas continuam entre mensagens (`--resume <session_id>`).

## Ferramentas expostas ao Claude

| Ferramenta | Uso |
|---|---|
| `get_problems` | problemas ativos (filtros por severidade e host) |
| `get_hosts` / `get_host_groups` | inventário, status, manutenção e interfaces |
| `get_items` | métricas de um host com último valor |
| `get_history` | histórico de uma métrica |
| `get_events` | eventos de problema/resolução por período |
| `get_triggers` | triggers de um host |
| `count_by` | contagens e rankings sem trazer as listas |
| `zabbix_info` | modo de conexão e versão do Zabbix |
| `zabbix_api_get` | leitura genérica em qualquer método `.get` da API |
| `propose_change` | **propõe** uma alteração (criar/alterar/excluir) — não executa |
| `get_change_status` | status/resultado de uma alteração proposta |

## Alterações no Zabbix (com confirmação)

1. O Claude consulta o estado atual e chama `propose_change` (ex.: `host.update`, `maintenance.create`, `event.acknowledge`, `host.delete`).
2. A tela mostra um cartão com o resumo e os parâmetros exatos → **Confirmar e executar** ou **Cancelar** (exclusões pedem uma segunda confirmação).
3. Só então o **servidor web** executa a chamada na API — o Claude nunca executa sozinho.
4. O resultado é mostrado no cartão e enviado ao Claude junto com a sua próxima mensagem.

Regras (`.env`): `ZABBIX_ALLOW_WRITE` liga/desliga (desligado no `.env.example`); `ZABBIX_WRITE_TOKEN` permite um token de escrita separado; `ZABBIX_WRITE_DENY` bloqueia prefixos (padrão: usuários, perfis, tokens, autenticação, configurações globais, scripts e ações); propostas expiram em `ZABBIX_CHANGE_TTL_MIN` minutos. Alterações sempre via API, mesmo no modo `db`. Histórico completo em `changes/audit.jsonl` (e na auditoria do próprio Zabbix).

## Dentro do Zabbix

Há também um [módulo para o frontend do Zabbix 7.0](zabbix_module/README.md), com o login e as permissões do próprio Zabbix.

<img src="docs/modulo-zabbix-inicio.jpg" alt="Agente Claude dentro do menu Monitoramento do Zabbix" width="900">

## Segurança

- A interface **não tem login**. Por padrão escuta só em `127.0.0.1`, recusa cabeçalhos `Host` desconhecidos e `POST` vindos de outra origem.
- O Markdown das respostas é sanitizado e imagens externas não são carregadas.
- Revise os parâmetros antes de confirmar: a lista de bloqueio é por prefixo de método e não cobre tudo (ex.: itens que executam comandos no agente). O limite real são as permissões do token no Zabbix, então use o mínimo necessário.
- Os dados consultados no Zabbix são enviados ao Claude (Anthropic). Confirme se a política da sua empresa permite.

## Economia de tokens

Medido no ambiente real (mesma pergunta "quantos problemas ≥ Alta e top 3 hosts"): **56,6 mil → 10,2 mil tokens de entrada (−82%)**.

| Técnica | Ganho |
|---|---|
| Prompt de sistema próprio (`--system-prompt`) no lugar do padrão do Claude Code | ~3,2 mil tokens a menos **por chamada** ao modelo (−44% da base) |
| Ferramentas devolvem tabela `col\|col` em vez de JSON | ~45% menor por consulta |
| Teto de tamanho por resposta (`TOOL_MAX_CHARS`, padrão 15000) e limites padrão menores | evita respostas gigantes |
| Ferramenta `count_by` para contagens/rankings | não traz listas inteiras para contar |
| **Consultas rápidas** no menu (problemas, indisponíveis, eventos, manutenção, inventário, alterações) | **0 tokens** — direto no Zabbix |
| Perfis ⚡ Econômico (Haiku + esforço baixo + resumido) / ⚖ Equilibrado / 🧠 Profundo | modelo adequado à pergunta |
| Medidor de contexto + "Resumir e começar nova" | conversas longas reenviam todo o histórico a cada pergunta |
| `--disable-slash-commands` e `--setting-sources ""` | não carrega skills nem CLAUDE.md do usuário |

## Instalação

1. Faça login no Claude Code uma vez: `claude` → `/login` (com a conta da assinatura).
2. Copie `.env.example` para `.env` e preencha:
   - **API:** `ZABBIX_MODE=api`, `ZABBIX_URL`, e `ZABBIX_TOKEN` (ou usuário/senha). Crie um usuário/token só de leitura no Zabbix.
   - **Banco:** `ZABBIX_MODE=db`, `ZABBIX_DB_TYPE=mysql|postgresql` e as credenciais. Use um usuário com `SELECT` apenas.
3. Rode `./start.ps1` (cria o venv, instala as dependências e sobe o servidor).
4. Abra http://127.0.0.1:8000

## Observações

- Compatível com Zabbix 5.0 a 7.x (autenticação ajustada pela versão detectada).
- No modo banco, o "último valor" dos itens vem das tabelas `history*` (os últimos 7 dias).
- Para expor na rede, altere `WEB_HOST=0.0.0.0` e informe o nome usado no navegador em `WEB_ALLOWED_HOSTS`. Coloque também um proxy com autenticação na frente (preservando o cabeçalho `Host`): a página não tem login próprio e qualquer pessoa com acesso usaria a sua conta Claude.
- O uso conta nos limites da sua assinatura Claude. Para uso por muitas pessoas, avalie a API.

## Licença

[MIT](LICENSE)
