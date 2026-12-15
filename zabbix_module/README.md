# Módulo do frontend do Zabbix

Coloca o agente em **Monitoramento → Agente Claude**, dentro do Zabbix (feito para o 7.0).

```
Navegador → Zabbix (módulo PHP) → agent_service.py (127.0.0.1:8010) → Claude CLI → MCP → API do Zabbix
```

- O login é o do Zabbix. O Claude, as consultas rápidas e as alterações usam o **sessionid do usuário logado**, então cada um vê e altera só o que o seu perfil permite, e a auditoria do Zabbix fica no nome dele.
- Alterações continuam exigindo confirmação na tela, e só quem propôs pode confirmar.
- O histórico de conversas fica no navegador de cada usuário.
- O app standalone (`app.py`) continua funcionando como antes.

<img src="../docs/modulo-zabbix-inicio.jpg" alt="Agente Claude dentro do menu Monitoramento do Zabbix" width="900">

<img src="../docs/modulo-zabbix-problemas.jpg" alt="Consulta rápida de problemas ativos dentro do Zabbix (nomes de hosts trocados por exemplos)" width="900">

_Os nomes de hosts e as descrições da tabela foram trocados por exemplos._

## Instalação (no servidor do frontend)

### 1. Serviço Python

```bash
sudo useradd -r -m -d /opt/zabbix-agente zbxagente
# copie para /opt/zabbix-agente/app: agent_service.py app.py changes.py mcp_server.py
# zabbix_client.py requirements.txt .env.example static/   (sem .venv, .env, changes/ e mcp.json)
cd /opt/zabbix-agente/app
sudo apt install -y python3-venv                 # Debian/Ubuntu; sem isso o venv falha em ensurepip
sudo chown -R zbxagente:zbxagente /opt/zabbix-agente   # a cópia feita como root deixa o app sem permissão
sudo -u zbxagente python3 -m venv .venv          # Python 3.10+
sudo -u zbxagente .venv/bin/pip install -r requirements.txt
sudo -u zbxagente cp .env.example .env && sudo chmod 600 .env
```

Instale o Claude Code **como** `zbxagente` e autentique com esse usuário:

```bash
sudo -iu zbxagente bash -c 'curl -fsSL https://claude.ai/install.sh | bash'
sudo -iu zbxagente ~/.local/bin/claude      # faz o /login pelo link; depois /exit
```

O binário fica em `/opt/zabbix-agente/.local/bin/claude` (use no `CLAUDE_BIN`). A alternativa ao login é uma API key (abaixo).

No `.env`:

```ini
ZABBIX_URL=http://127.0.0.1/zabbix/api_jsonrpc.php   # o MESMO Zabbix do frontend (teste o caminho, veja abaixo)
ZABBIX_ALLOW_WRITE=false                              # true para permitir propostas de alteração
AGENT_SERVICE_KEY=<saída de: openssl rand -hex 24>
CLAUDE_BIN=/caminho/completo/do/claude
```

`ZABBIX_TOKEN` e usuário/senha não são usados pelo módulo.

O caminho da API varia (`/api_jsonrpc.php` ou `/zabbix/api_jsonrpc.php`). Teste; um 404 do Apache significa caminho errado, e uma resposta JSON (mesmo um erro) significa caminho certo:

```bash
curl -s -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' http://127.0.0.1/zabbix/api_jsonrpc.php
```

`/etc/systemd/system/zabbix-agente.service`:

```ini
[Unit]
Description=Agente Claude para o Zabbix
After=network.target

[Service]
User=zbxagente
WorkingDirectory=/opt/zabbix-agente/app
ExecStart=/opt/zabbix-agente/app/.venv/bin/python agent_service.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now zabbix-agente
```

### 2. Módulo

```bash
sudo cp -r zabbix_module/claude_agent /usr/share/zabbix/modules/
cd /usr/share/zabbix/modules/claude_agent
sudo cp config.example.php config.php     # preencha 'key' com o mesmo AGENT_SERVICE_KEY
sudo chown root:www-data config.php && sudo chmod 640 config.php   # RHEL: grupo apache ou nginx
```

No Zabbix: **Administração → Geral → Módulos → Escanear diretório** e habilite **Agente Claude**.

### 3. Perfis

Em **Usuários → Perfis de usuário**, o perfil precisa ter acesso ao módulo e **acesso à API habilitado**. Sem a API, o status mostra "API sem acesso". Use isso também para limitar quem enxerga o módulo.

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| "Serviço do agente indisponível" | serviço parado; no RHEL, SELinux (`setsebool -P httpd_can_network_connect on`); frontend em container (127.0.0.1 não é o host: ajuste `url` no `config.php` e `AGENT_SERVICE_HOST`) |
| "Chave do serviço inválida" | `config.php` diferente do `.env` |
| "Claude CLI indisponível" | `CLAUDE_BIN` errado ou login feito com outro usuário (teste: `sudo -u zbxagente $CLAUDE_BIN --version`) |
| `Unit zabbix-agente.service not found` | o arquivo do systemd ainda não foi criado |
| Módulo habilitado, mas a tela falha | a pasta deve se chamar `views` (plural); veja `/var/log/apache2/error.log` |

## Cuidados

- O serviço recebe o sessionid dos usuários: mantenha em `127.0.0.1`. Se precisar ficar em outra máquina, coloque TLS na frente.
- **Vários usuários:** uma assinatura pessoal do Claude não deve ser compartilhada. Use uma API key: defina `ANTHROPIC_API_KEY` e `CLAUDE_USE_API_KEY=true` no `.env`.
- Os dados consultados são enviados à Anthropic. Confirme se a política da empresa permite.
- Rode um único processo do serviço (as conversas em andamento ficam em memória).
- A tela carrega `marked` e `DOMPurify` do jsdelivr; o navegador do usuário precisa alcançar a internet.
