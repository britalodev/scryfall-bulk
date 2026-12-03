# Instalação do `scryfall-bulk`

Guia completo de instalação do servidor MCP do Scryfall Bulk, do zero até o
cliente MCP conectado.

## Índice

1. [Como funciona](#como-funciona)
2. [O token (a chave da API)](#o-token-a-chave-da-api)
3. [Pré-requisitos](#pré-requisitos)
4. [Escolha o seu caminho](#escolha-o-seu-caminho)
   - [Caminho A — Docker Compose (recomendado)](#caminho-a--docker-compose-recomendado)
   - [Caminho B — Python local, sem Docker](#caminho-b--python-local-sem-docker)
   - [Caminho C — Kubernetes (k3s)](#caminho-c--kubernetes-k3s)
   - [Caminho D — Servidor Linux com systemd](#caminho-d--servidor-linux-com-systemd)
5. [Conectar seu cliente MCP](#conectar-seu-cliente-mcp)
6. [Configuração](#configuração)
7. [Troubleshooting](#troubleshooting)
8. [Testes](#testes)
9. [Operação](#operação)

---

## Como funciona

O Scryfall publica o catálogo inteiro em arquivos "bulk" (JSONL comprimido).
O Scryfall publica o catálogo inteiro em arquivos "bulk" (JSONL comprimido).
Em vez de consultar a API carta a carta (2 req/s, gera 429), o servidor:

1. baixa os arquivos bulk **1x por dia** (uma única chamada à API, o resto vai
   de `data.scryfall.io`, que não tem limite de taxa);
2. indexa tudo num **SQLite local** (~256 MB);
3. serve as consultas MCP lendo esse índice em modo **read-only** (~1,2 ms por
   carta).

O índice é trocado **atomicamente** (o sync escreve num `.tmp` e faz
`os.replace`), então o servidor nunca lê um banco pela metade. E um **lock de
arquivo** impede que dois syncs rodem ao mesmo tempo (o CronJob do cluster e o
autosync do servidor nunca colidem).

```
cliente MCP
   │  HTTP POST /mcp  (Bearer token)
   ▼
servidor MCP ──leitura──► /data/scryfall.sqlite3   (read-only)
   ▲                              ▲
   │                              │ escrita (1x/dia)
   └──── autosync (26 h) ◄── CronJob ──► data.scryfall.io
```

---

## O token (a chave da API)

O endpoint HTTP exige um header `Authorization: Bearer <token>`. O token é uma
senha que **você inventa** — não existe cadastro nenhum.

### 1. Gere um token

```bash
# gere UMA vez e anote o valor:
openssl rand -hex 32

# ou, sem openssl:
python -c "import secrets;print(secrets.token_hex(32))"
```

Guarde o valor: é o mesmo que vai no servidor **e** no cliente.

### 2. Coloque o valor no servidor

| Caminho | Onde |
|---|---|
| Docker Compose | no `.env`: `MCP_TOKEN=...` |
| Python local | no `.env` ou no ambiente |
| Kubernetes | num Secret: `kubectl -n scryfall create secret generic scryfall-bulk --from-literal=token=SEU_TOKEN` |
| systemd | em `/etc/scryfall-bulk.env` (modo `0600`) |

### 3. Esqueceu o token? Dá para ler de volta

```bash
# Kubernetes
kubectl -n scryfall get secret scryfall-bulk -o jsonpath='{.data.token}' | base64 -d; echo

# systemd
sudo cat /etc/scryfall-bulk.env
```

### 4. Testar se o token está certo

```bash
curl -i http://localhost:8000/mcp \
  -H "Authorization: Bearer $MCP_TOKEN" \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"1"}}}'
```

* **200** = token ok
* **401** = token não bate

---

## Pré-requisitos

| Caminho | O que precisa |
|---|---|
| Docker Compose | Docker + Compose v2. ~2 GB de disco livre (o snapshot). |
| Python local | Python 3.12+. ~2 GB de disco livre. |
| Kubernetes | um cluster k8s + kubectl. StorageClass `local-path` (padrão do k3s). |
| systemd | Python 3.12 + um usuário de serviço. ~2 GB de disco. |

Espaço em disco: o índice tem **256 MB** e os `.gz` em cache **497 MB**. Se
você não usa a tradução PT (`SCYFALL_BULK_TRANSLATIONS=` vazio), o cache cai
para ~110 MB.

---

## Escolha o seu caminho

| Caminho | Quando usar |
|---|---|
| **A — Docker Compose** | máquina local, homelab sem k8s, teste rápido |
| **B — Python local** | desenvolvimento, depurar o código |
| **C — Kubernetes** | o homelab (k3s) — é o que está rodando aqui |
| **D — systemd** | servidor Linux sem Docker e sem k8s |

---

## Caminho A — Docker Compose (recomendado)

### 1. Clone e configure

```bash
git clone https://github.com/britalodev/scryfall-bulk.git
cd scryfall-bulk
cp .env.example .env

# gera o token e grava no .env (Linux):
export MCP_TOKEN="$(openssl rand -hex 32)"
echo "$MCP_TOKEN"                        # anote: vai no cliente MCP também
sed -i "s|^MCP_TOKEN=.*|MCP_TOKEN=$MCP_TOKEN|" .env

# Windows (PowerShell):
#   $env:MCP_TOKEN = python -c "import secrets;print(secrets.token_hex(32))"
#   (Get-Content .env) -replace '^MCP_TOKEN=.*', "MCP_TOKEN=$env:MCP_TOKEN" | Set-Content .env
```

### 2. Suba

```bash
docker compose -f docker/docker-compose.yml up -d
```

Na **primeira** subida o servidor baixa ~500 MB de bulk files e indexa: leva
**2 a 5 minutos** (depende da internet). Acompanhe:

```bash
docker compose -f docker/docker-compose.yml logs -f scryfall-bulk
```

### 3. Verifique

```bash
curl http://localhost:8000/healthz
# {"status":"ok","service":"scryfall-bulk","db_path":"/data/scryfall.sqlite3",...}
```

### 4. Teste de ponta a ponta

```bash
curl http://localhost:8000/mcp \
  -H "Authorization: Bearer $MCP_TOKEN" \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"scryfall_search_cards","arguments":{"query":"Mishra, Eminent One"}}}'
```

### Comandos do dia a dia

```bash
docker compose -f docker/docker-compose.yml logs -f      # log
docker compose -f docker/docker-compose.yml restart      # reinicia
docker compose -f docker/docker-compose.yml down         # para (o volume fica)
docker compose -f docker/docker-compose.yml down -v      # para e APAGA o snapshot
```

---

## Caminho B — Python local, sem Docker

### Instale

```bash
git clone https://github.com/britalodev/scryfall-bulk.git
cd scryfall-bulk

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env             # e troque o MCP_TOKEN
```

### Sincronize (1x)

```bash
python -m scryfall_bulk.sync
# snapshot pronto em 94.7s -> /home/user/.cache/scryfall-bulk/scryfall.sqlite3
```

### Rode no modo stdio (cliente local)

```bash
python -m scryfall_bulk.server
```

### Ou no modo HTTP (mesma config do cluster)

```bash
export MCP_TRANSPORT=http
export MCP_HOST=127.0.0.1
export MCP_PORT=8000
export MCP_TOKEN="$(grep '^MCP_TOKEN=' .env | cut -d= -f2)"
python -m scryfall_bulk.server
```

---

## Caminho C — Kubernetes (k3s)

Este é o caminho usado no homelab. O cluster **não tem registry de imagens**,
então o código vai num Secret (tarball base64 — ConfigMap não aceita chaves
com `/`) e as dependências são instaladas por um initContainer.

### 1. Prepare o namespace e os secrets

```bash
kubectl apply -f k8s/namespace.yaml

# 1) token: gere UMA vez e anote - o mesmo valor vai no cliente MCP
export MCP_TOKEN="$(openssl rand -hex 32)"
echo "$MCP_TOKEN"

# 2) código-fonte: o cluster não tem registry, então vai num Secret como tarball
tar -czf scryfall-bulk-src.tar.gz -C src scryfall_bulk
base64 -w0 scryfall-bulk-src.tar.gz > scryfall-bulk-src.tar.gz.b64
kubectl -n scryfall create secret generic scryfall-bulk-src \
  --from-file=src.b64=scryfall-bulk-src.tar.gz.b64 --dry-run=client -o yaml | kubectl apply -f -

# 3) o token no Secret (usa o mesmo $MCP_TOKEN de cima)
kubectl -n scryfall create secret generic scryfall-bulk \
  --from-literal=token="$MCP_TOKEN" --dry-run=client -o yaml | kubectl apply -f -
```

### 2. Aplique

```bash
kubectl apply -f k8s/mcp.yaml
kubectl apply -f k8s/sync-cronjob.yaml
```

### 3. Exponha (Ingress)

O `k8s/mcp.yaml` já traz o Ingress com o host `mcp-scryfall.britalodev.com`.
Esse host precisa existir no DNS:

| Onde | O quê |
|---|---|
| Cloudflare | registro `A`/`CNAME` `mcp-scryfall.britalodev.com` → o IP público do cluster (ou o do Traefik) |
| Cloudflare | "Proxy status": **Proxied** (o Cloudflare fala HTTPS com o cluster) |

Verifique o Ingress:

```bash
kubectl -n scryfall get ingress
# NAME            CLASS     HOSTS                            ADDRESS   PORT
# scryfall-bulk   traefik   mcp-scryfall.britalodev.com     192.168…  80
```

### 4. Um script faz tudo isso

```powershell
# Windows (a partir de um clone do repo)
.\scripts\deploy.ps1                    # rotaciona o token
.\scripts\deploy.ps1 -Token "meu-token" # fixa o token
.\scripts\deploy.ps1 -SkipTokenRotation # mantém o token atual
```

```bash
# Linux/macOS — o mesmo script, com pwsh:
pwsh ./scripts/deploy.ps1
```

O script empacota o código, cria/atualiza os Secrets, aplica os manifests,
**força o rollout** (o Secret sozinho não reinicia o pod) e espera o pod ficar
pronto. Na primeira subida ele baixa o snapshot: **aguarde alguns minutos**.

### 5. O CronJob de sync

`k8s/sync-cronjob.yaml` roda **todo dia às 05:17** (horário de São Paulo):

```bash
kubectl -n scryfall get cronjob
kubectl -n scryfall get jobs          # histórico
kubectl -n scryfall logs job/scryfall-bulk-sync-XXXX   # log de uma execução
```

Disparar na mão:

```bash
kubectl -n scryfall create job --from=cronjob/scryfall-bulk-sync sync-manual
```

### Notas do cluster

- **Volume**: o snapshot vive num PVC de 3 Gi (`local-path`, `ReadWriteOnce`).
  O PV fica amarrado a um nó — se aquele nó cair, o pod fica `Pending` até o nó
  voltar. Para mover, apague o PVC e o pod (o snapshot é rebaixado).
- **1 réplica**: o índice é lido em read-only, mas o autosync escreve. Uma
  réplica só evita que dois pods disputem o mesmo arquivo `.tmp`.
- **PVC e CronJob**: os dois montam o **mesmo** PVC (`scryfall-bulk-data`).
- **Sem registry**: quando houver um, troque a imagem por
  `ghcr.io/britalodev/scryfall-bulk-mcp:0.1.0` e apague o initContainer
  `install` e o volume `src`.

---

## Caminho D — Servidor Linux com systemd

### 1. Dependências

```bash
sudo apt install -y python3.12 python3.12-venv
sudo useradd --system --create-home --home-dir /var/lib/scryfall-bulk scryfall-bulk
```

### 2. Código

```bash
sudo -u scryfall-bulk git clone https://github.com/britalodev/scryfall-bulk.git /opt/scryfall-bulk
sudo -u scryfall-bulk python3.12 -m venv /opt/scryfall-bulk/.venv
sudo -u scryfall-bulk /opt/scryfall-bulk/.venv/bin/pip install /opt/scryfall-bulk
sudo mkdir -p /var/lib/scryfall-bulk && sudo chown scryfall-bulk:scryfall-bulk /var/lib/scryfall-bulk
```

### 3. O serviço

`/etc/scryfall-bulk.env` (modo `0600`):

```bash
SCYFALL_BULK_HOME=/var/lib/scryfall-bulk
SCYFALL_BULK_TRANSLATIONS=pt
MCP_TRANSPORT=http
MCP_HOST=127.0.0.1
MCP_PORT=8000
MCP_PATH=/mcp
MCP_ALLOWED_HOSTS=localhost,localhost:*,mcp-scryfall.britalodev.com,mcp-scryfall.britalodev.com:*
MCP_TOKEN=SEU_TOKEN
```

```bash
sudo chmod 600 /etc/scryfall-bulk.env
```

`/etc/systemd/system/scryfall-bulk.service`:

```ini
[Unit]
Description=Servidor MCP do Scryfall Bulk
After=network-online.target

[Service]
Type=simple
User=scryfall-bulk
Group=scryfall-bulk
EnvironmentFile=/etc/scryfall-bulk.env
ExecStart=/opt/scryfall-bulk/.venv/bin/python -m scryfall_bulk.server
WorkingDirectory=/opt/scryfall-bulk
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now scryfall-bulk
sudo systemctl status scryfall-bulk
```

### 4. Sincronização diária

```bash
# /etc/systemd/system/scryfall-bulk-sync.service
[Unit]
Description=Sync do snapshot do Scryfall

[Service]
Type=oneshot
User=scryfall-bulk
EnvironmentFile=/etc/scryfall-bulk.env
ExecStart=/opt/scryfall-bulk/.venv/bin/python -m scryfall_bulk.sync
```

```bash
# /etc/systemd/system/scryfall-bulk-sync.timer
[Unit]
Description=Sync diário do snapshot do Scryfall

[Timer]
OnCalendar=*-*-* 05:17:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now scryfall-bulk-sync.timer
systemctl list-timers | grep scryfall
```

### 5. Reverse proxy com TLS (recomendado)

Não exponha a porta 8000 direto na internet. Use nginx ou Caddy:

```nginx
# /etc/nginx/sites-available/scryfall-bulk
server {
    listen 443 ssl http2;
    server_name mcp-scryfall.britalodev.com;

    ssl_certificate     /etc/letsencrypt/live/mcp-scryfall.britalodev.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/mcp-scryfall.britalodev.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;

        # o MCP Streamable HTTP mantém a conexão viva
        proxy_read_timeout 300s;
        proxy_buffering off;
    }
}
```

---

## Conectar seu cliente MCP

### opencode

`~/.config/opencode/opencode.json`:

```json
{
  "mcp": {
    "servers": {
      "scryfall-bulk": {
        "type": "remote",
        "url": "http://mcp-scryfall.britalodev.com/mcp",
        "headers": { "Authorization": "Bearer SEU_TOKEN" },
        "timeout": {
          "startup": 60000,
          "catalog": 30000,
          "execution": 300000
        }
      }
    }
  }
}
```

> **O `timeout` é obrigatório.** O padrão do opencode é **5 s** de execution
> timeout. Uma consulta normal é leitura de SQLite (~1 ms), mas a **primeira**
> chamada pode disparar o revalidate do snapshot (~95 s) quando o índice passa
> de 26 h. 300 s evita o timeout.

Registro automático:

```bash
python scripts/register_opencode.py --url http://mcp-scryfall.britalodev.com/mcp --token SEU_TOKEN
python scripts/register_opencode.py --show
python scripts/register_opencode.py --remove
```

### Claude Desktop / Cursor / Windsurf / Cline

```
URL:   http://mcp-scryfall.britalodev.com/mcp
Token: Bearer SEU_TOKEN
```

`claude_desktop_config.json` (Claude Desktop):

```json
{
  "mcpServers": {
    "scryfall-bulk": {
      "type": "http",
      "url": "http://mcp-scryfall.britalodev.com/mcp",
      "headers": { "Authorization": "Bearer SEU_TOKEN" }
    }
  }
}
```

### Qualquer cliente em Python

```python
from fastmcp import Client

async with Client(
    "http://mcp-scryfall.britalodev.com/mcp",
    auth="SEU_TOKEN",
) as client:
    result = await client.call_tool(
        "scryfall_search_cards", {"query": "Mishra, Eminent One"}
    )
    print(result)
```

### Wrapper stdio (opcional)

Para quem prefere o cliente falando por stdio com o servidor remoto:

```bash
# mcp-remote é o proxy oficial da referência MCP:
npx -y mcp-remote http://mcp-scryfall.britalodev.com/mcp \
  --header "Authorization: Bearer SEU_TOKEN"
```

---

## Configuração

### Dados

| Variável | Padrão | Significado |
|---|---|---|
| `SCYFALL_BULK_HOME` | `~/.cache/scryfall-bulk` | raiz dos dados |
| `SCYFALL_BULK_DB` | `$HOME/scryfall.sqlite3` | caminho do índice |
| `SCYFALL_BULK_FILES` | `oracle_cards,default_cards,rulings` | tipos a indexar |
| `SCYFALL_BULK_TRANSLATIONS` | `pt` | idiomas extraídos do `all_cards` (vazio = não baixa 389 MB) |
| `SCYFALL_BULK_AUTOSYNC` | `1` | revalida o snapshot se estiver velho |
| `SCYFALL_BULK_MAX_AGE_H` | `26` | idade máxima do snapshot (horas) |
| `SCYFALL_BULK_TIMEOUT_S` | `600` | timeout do download de cada bulk file |

### MCP

| Variável | Padrão | Significado |
|---|---|---|
| `MCP_TRANSPORT` | `stdio` | `stdio` (local) ou `http` (homelab) |
| `MCP_HOST` | `127.0.0.1` | bind do servidor HTTP |
| `MCP_PORT` | `8000` | porta do servidor HTTP |
| `MCP_PATH` | `/mcp` | caminho do endpoint MCP |
| `MCP_TOKEN` | — | token Bearer (obrigatório no modo http) |
| `MCP_ALLOWED_HOSTS` | `localhost,...` | hosts aceitos no header `Host` (proteção DNS-rebinding) |
| `LOG_LEVEL` | `INFO` | nível de log |

---

## Troubleshooting

### `401 Unauthorized`

O token não bate (ou não foi enviado).

```bash
# o que o servidor espera:
kubectl -n scryfall get secret scryfall-bulk -o jsonpath='{.data.token}' | base64 -d; echo
```

Confira se o cliente está mandando `Authorization: Bearer <token>` — sem o
prefixo `Bearer`, o FastMCP rejeita.

### `403` na resposta

O `Host` enviado não está na allowlist. Em cluster, o Ingress reescreve o
Host; se você acessou por outro nome (IP, `localhost`), a proteção
DNS-rebinding bloqueia. Adicione o host:

```bash
kubectl -n scryfall set env deploy/scryfall-bulk "MCP_ALLOWED_HOSTS=host1,host1:*,host2,host2:*"
```

### O pod fica em `Pending`

O PVC (`local-path`, `ReadWriteOnce`) está amarrado a um nó. Ou o nó do PV
caiu, ou o pod foi agendado em outro nó. Veja:

```bash
kubectl -n scryfall describe pvc scryfall-bulk-data | tail -20
kubectl get pv -o wide
```

A correção: apagar o PVC e deixar o pod recriar (o snapshot é rebaixado) ou
garantir que o nó do PV está de pé.

### `ImagePullBackOff` / `dial tcp: lookup registry-1.docker.io`

O cluster está sem internet para o registry. No caminho k3s deste projeto o
código vai num Secret, então o único pull é a imagem base
`python:3.12-slim-bookworm`.

### O primeiro start demora muito

É o download do bulk: ~500 MB e indexação. **2 a 5 minutos**. Acompanhe:

```bash
kubectl -n scryfall logs -f deploy/scryfall-bulk -c sync
```

### `database is locked`

Dois syncs ao mesmo tempo. Não deveria acontecer (há trava de arquivo), mas se
você disparou o CronJob e o autosync juntos, um dos dois sai com
`{"skipped": true, ...}` — inofensivo. O índice em disco nunca fica corrompido:
o sync escreve num `.tmp` e troca atomicamente.

### A busca em português parou de funcionar

`SCYFALL_BULK_TRANSLATIONS=pt` desliga a tradução. O `all_cards` (389 MB) é
quem traz o nome impresso em português. Sem ele, a busca cai no inglês.

### `429 Too Many Requests` do Scryfall

Você está usando a API, não o bulk. Aponte para o servidor MCP (que lê o
índice local) em vez de chamar `scryfall.com` direto.

---

## Testes

```bash
pip install -e ".[dev]"
pytest -v
```

Os testes rodam contra um SQLite temporário, sem rede.

---

## Operação

### O que o `scryfall_bulk_status` devolve

```json
{
  "age_hours": 3.2,
  "synced_at": "2026-12-03T05:17:22",
  "rows": {"card": 39412, "printing": 120278, "translation": 38896, "ruling": 80941},
  "db_path": "/data/scryfall.sqlite3",
  "source": "https://scryfall.com/docs/api/bulk-data"
}
```

### Backup do snapshot

O índice é reconstruível: basta rodar o sync de novo. Se quiser guardar:

```bash
kubectl -n scryfall exec deploy/scryfall-bulk -- \
  sh -c "cp /data/scryfall.sqlite3 /tmp/s.sqlite3 && cat /tmp/s.sqlite3" > snapshot.sqlite3
```

### Manutenção

| Ação | Como |
|---|---|
| Atualizar agora | `kubectl -n scryfall create job --from=cronjob/scryfall-bulk-sync sync-manual` |
| Ver o log do sync | `kubectl -n scryfall logs -n scryfall job/<job>` |
| Recomeçar do zero | apague o PVC (`kubectl -n scryfall delete pvc scryfall-bulk-data`) e o pod |
| Mudar de versão do Scryfall | ajuste `SCYFALL_BULK_FILES` / `SCYFALL_BULK_TRANSLATIONS` e rode o sync com `SCYFALL_BULK_FORCE=1` |

### Limites conhecidos

- O snapshot tem **no máximo 1 dia** de idade (o Scryfall atualiza 1x/dia).
- Preços em **USD** — para BRL, use o [ligamagic-mcp](https://github.com/britalodev/ligamagic-mcp).
- O `all_cards` (389 MB) só é baixado se `SCYFALL_BULK_TRANSLATIONS` tiver `pt`.

---

## Licença

MIT
