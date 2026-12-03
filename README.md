# scryfall-bulk

Cache local dos **bulk data files** do [Scryfall](https://scryfall.com/), servido
como servidor **MCP**.

O objetivo é eliminar as chamadas ao `scryfall.com` durante pesquisa e montagem
de decks: **uma única chamada de API por dia** baixa o snapshot completo, e
todas as consultas passam a ser leitura de um índice SQLite local.

Roda no seu homelab (k3s + Traefik) e é acessado por qualquer cliente MCP via
**Streamable HTTP** com token Bearer.

> ## 📦 Instalação
>
> **Guia completo: [`docs/INSTALL.md`](docs/INSTALL.md)** — 4 caminhos
> (Docker Compose, Python local, Kubernetes, systemd), configuração de todos os
> clientes MCP e troubleshooting.
>
> ```bash
> git clone https://github.com/britalodev/scryfall-bulk.git
> cd scryfall-bulk
> cp .env.example .env
> export MCP_TOKEN="$(openssl rand -hex 32)"
> sed -i "s|^MCP_TOKEN=.*|MCP_TOKEN=$MCP_TOKEN|" .env
>
> docker compose -f docker/docker-compose.yml up -d
> curl http://localhost:8000/healthz
> ```

```
IA (Claude Desktop, Cursor, opencode, n8n, agente próprio)
   │  MCP Streamable HTTP + Bearer token
   ▼
┌───────────── k3s · namespace "scryfall" ──────────────┐
│  Deployment scryfall-bulk   (1 réplica)                 │
│      FastMCP · índice SQLite · snapshot 1x/dia         │
│         │                                               │
│  CronJob scryfall-bulk-sync  (diário, 05:17)          │
│         │ baixa o bulk e reindexa no mesmo PVC         │
└───────────────────────┬─────────────────────────────────┘
                        ▼
                  data.scryfall.io
```

---

## Tools

| Tool | Retorna |
|---|---|
| `scryfall_search_cards(query, limit)` | cartas por nome (**inglês ou português**), preço USD, formatos legais, `commander_legal`, impressão mais barata |
| `scryfall_get_card(name, edition)` | mana, tipo, texto Oracle, identidade de cor, legalidades por formato, todas as impressões com preço, imagem, traduções |
| `scryfall_rulings(name, limit)` | rulings oficiais da Wizards (paridade verificada contra a página do site) |
| `scryfall_bulk_status()` | idade do snapshot, contagem de linhas, origem dos dados |

---

## Por que bulk data

A própria documentação do Scryfall é explícita:

> If you need to rapidly look up card names, prices, or resolve a large number
> of card images, you must use the bulk data files.

E o limite de taxa da API é agressivo: `/cards/search` e `/cards/named` são
**2 req/s**, `/cards/manifest` é **10/min**, o resto é 10/s. Em um fluxo de
montagem de deck com dezenas de cartas, isso vira 429 e espera — medido durante
o desenvolvimento deste projeto: **a API recusou consultas isoladas de uma
carta com HTTP 429**, enquanto `data.scryfall.io` serviu 389 MB sem limite
nenhum.

Os arquivos em `data.scryfall.io` **não têm limite de taxa**.

## Arquivos usados

| Tipo | Conteúdo | Comprimido | Usado para |
|---|---|---|---|
| `oracle_cards` | 1 objeto por `oracle_id` (39.412) | 24 MB | ficha de jogo, texto Oracle, legalidades |
| `default_cards` | todas as impressões em inglês (120.278) | 78 MB | preços por edição, imagem, coletor |
| `all_cards` | todas as impressões, todos os idiomas (389 MB) | 389 MB | **traduções** (nome em português) |
| `rulings` | rulings oficiais (80.941) | 5 MB | conferir regra antes de afirmar combo |
| `oracle_tags` | tags do Tagger | 6 MB | flavor tags (opcional) |

Só `all_cards` traz as traduções: `default_cards` mantém o idioma impresso
apenas quando a carta não existe em inglês, e por isso tem 3 cartas em
português (contra 38.896 no `all_cards`).

## Números medidos

| Métrica | Valor |
|---|---|
| Sincronização completa (download + indexação) | **94,7 s** (389 MB a ~20 MB/s) |
| Chamadas à API do Scryfall por dia | **1** (`GET /bulk-data`) |
| Resolução local | **1,2 ms/carta** |
| Decklist real do usuário (709 cartas únicas) | **0,84 s** local |
| Mesma coisa via API (`/cards/named`, 2 req/s) | **~354 s** de espera mínima + risco de 429 |
| Tamanho do índice | 256 MB (+ 497 MB dos `.gz` em cache, dispensáveis) |

---

## Busca por nome em português

O nome oficial em português vem de `printed_name` (o campo `name` do objeto de
carta é sempre o inglês). As 38.896 impressões `pt` do Scryfall são as
reimpressões brasileiras — "Raivoso Phyrexiano", "Tempestade do Eco",
"Quartel-general de Spara", "Mishra, O Eminente" — cobrindo 164 edições.

Cobertura: onde existe impressão em português, o nome resolve. Onde não existe,
a busca cai no inglês (e no fuzzy por distância de edição).

---

## Uso local (stdio)

```bash
# 1. sincronizar (1 chamada de API + downloads; ~95 s com all_cards)
python -m scryfall_bulk.sync

# 2. status do snapshot
python -c "from scryfall_bulk.store import Store; import json; print(json.dumps(Store('~/.cache/scryfall-bulk/scryfall.sqlite3').stats(), indent=2, ensure_ascii=False))"

# 3. auditar uma decklist (filtro por USD + legalidade em Commander)
python scripts/deck_audit.py "C:\mtgdecks\Mishra-Eminent-One-Commander10\Mishra-Eminent-One-Commander10.txt"
```

Servidor MCP (stdio):

```bash
python -m scryfall_bulk.server
```

Registro no opencode (`~/.config/opencode/opencode.json`):

```json
"scryfall-bulk": {
  "type": "local",
  "command": ["C:\\...\\scryfall-bulk-venv\\Scripts\\python.exe", "-m", "scryfall_bulk.server"]
}
```

Atualização diária: `scripts/install_task.ps1` (Task Scheduler, 05:10) — ou
simplesmente o próprio MCP revalida quando o snapshot passa de 26 h
(`SCYFALL_BULK_AUTOSYNC`).

---

## Configuração

| Variável | Padrão | Significado |
|---|---|---|
| `SCYFALL_BULK_HOME` | `~/.cache/scryfall-bulk` | raiz dos dados |
| `SCYFALL_BULK_DB` | `$HOME/scryfall.sqlite3` | caminho do índice |
| `SCYFALL_BULK_FILES` | `oracle_cards,default_cards,rulings` | tipos a indexar |
| `SCYFALL_BULK_TRANSLATIONS` | `pt` | idiomas extraídos do `all_cards` (vazio = não baixa 389 MB) |
| `SCYFALL_BULK_AUTOSYNC` | `1` | revalida o snapshot se estiver velho |
| `SCYFALL_BULK_MAX_AGE_H` | `26` | idade máxima do snapshot (horas) |
| `MCP_TRANSPORT` | `stdio` | `stdio` (local) ou `http` (homelab) |
| `MCP_TOKEN` | — | token Bearer do endpoint HTTP |
| `MCP_PATH` | `/mcp` | caminho do endpoint HTTP |
| `MCP_ALLOWED_HOSTS` | `localhost,...` | hosts aceitos no header `Host` (DNS-rebinding) |

---

## Limitações

- **Preços em USD.** O Scryfall publica `usd`, `usd_foil`, `eur`, `eur_foil`,
  `tix` — não há BRL. A confirmação de preço continua sendo com a
  [LigaMagic](https://github.com/britalodev/ligamagic-mcp).
- **Preço desatualizado.** O Scryfall avisa que os preços bulk ficam
  "perigosamente desatualizados" após 24 h; use-os como filtro, não como valor final.
- **Tradução PT é o nome impresso**, não o nome oficial em português: nem toda
  carta tem impressão em português, e onde existe o texto pode divergir do
  usado pela LigaMagic. Serve para resolver nomes, não para depender dela.
- **Rulings cobrem 20.387 cartas** (das 39.412): cartas sem ruling publicado no
  Scryfall retornam lista vazia — não é falha do índice.

## Estrutura

```
src/scryfall_bulk/
├─ server.py    FastMCP: tools, auth, transporte
├─ store.py     leitura do índice SQLite (read-only)
├─ sync.py      download do bulk + indexação + troca atômica
├─ schema.py    DDL do SQLite
├─ normalize.py normalização de nome (busca por nome em PT/EN)
└─ config.py    settings (env)
```

## Licença

MIT
