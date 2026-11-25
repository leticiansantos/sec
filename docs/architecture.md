# Arquitetura — `/sec`, secretária local (v3: código separado dos dados)

Status: proposta para validação · 2026-11-23 · Dono: tech-lead (run ap1, rodada 4)
**Atualização 2026-11-25 (run sqlite1, schema 2):** os dados passam a viver em SQLite (`sec.db`, fora do git) com um dump de texto versionado (`sec.sql`). Ver **A12**. Onde A0, A3, A6 e A8 falam de arquivos Markdown de dados, vale A12.
Histórico: as versões anteriores (v1 e v2) estão arquivadas na pasta de dados da primeira usuária, fora deste repo. O detalhe de comandos, formato dos dados, pull e importação que estava na v2 agora está em [`CONTRACTS.md`](CONTRACTS.md).
O quê/por quê: [`prd.md`](prd.md). Identificadores em inglês, texto em pt-BR.

Este documento tem **duas partes**:
- **Parte A — a ferramenta** (genérica, sem nenhum valor pessoal). Depois do item R.6 do backlog, ela é movida para `sec/docs/architecture.md`, dentro do repositório de código.
- **Parte B — a instância da primeira usuária** (os valores dela, evidências do Slack e do Doc dela, decisões). Fica na pasta de dados, em `docs/instance.md`.

---

# Parte A — a ferramenta `sec`

## A0. Resumo
- **Dois repositórios git, um dentro do outro:**
  - **código**: `<data>/sec/`, reutilizável, com remote GitHub pessoal no futuro (só com OK explícito);
  - **dados**: `<data>/`, local, sem remote, onde vive o undo. O `.gitignore` dos dados exclui `sec/`.
- **Nenhum valor pessoal no código.** Tudo o que é da pessoa (IDs do Slack, prefixo, fuso, parceiros, doc de pendências, idioma) vem de `<data>/sec.toml`.
- **O skill fica no repo** (`sec/skill/`). O `install.sh` cria o link `<data>/.claude/skills/sec → ../../sec/skill` e grava a trava "nunca agir" em `<data>/.claude/settings.local.json`.
- **O hook-guarda lê o `sec.toml`** para saber o único canal permitido.
- **O repo de código tem um guarda de vazamento** (pre-commit + pre-push) que recusa qualquer arquivo fora dos caminhos de código e qualquer padrão de dado pessoal, incluindo padrões tirados do próprio `sec.toml` e do índice de clientes.
- **Push** só com `SEC_ALLOW_PUSH=1`, ou seja, ação consciente dela. Sem remote até ela decidir.

```
<data>/                         ← git de DADOS (local, sem remote; undo aqui)
├── sec.toml                    config pessoal (gerado pelo install.sh)
├── sec.sql                     dump de texto de todos os dados (versionado; schema 2, ver A12)
├── sec.db                      SQLite reconstruído do sec.sql (no .gitignore)
├── knowledge/clients/assets/   imagens (continuam arquivos)
├── state/tmp/                  no .gitignore
├── acceptance/                 roteiro de aceitação com os casos REAIS dela (fora do repo de código)
├── docs/{instance.md, prd-instance.md, archive/}    histórico e decisões pessoais
├── CLAUDE.md                   instruções pessoais (já existe)
├── .claude/
│   ├── settings.local.json     trava "nunca agir" (gerada pelo install; ver A5)
│   └── skills/sec  →  ../../sec/skill      (symlink)
├── .gitignore                  sec/  .venv/  state/tmp/  .team/
└── sec/                        ← git de CÓDIGO (ignorado pelo git de dados)
    ├── skill/{SKILL.md, scripts/sec.py}
    ├── hooks/{slack_guard.py, leak_guard.py, pre-commit, pre-push}
    ├── templates/{sec.toml.example, pendencias.md, client.md, accounts.md, settings.local.json.tmpl, gitignore-data}
    ├── tests/{fixtures/ (só sintéticos), test_*.py}
    ├── docs/{prd.md, architecture.md, todo.md}   (genéricos, depois do R.6)
    ├── .claude/settings.json   trava de desenvolvimento (sem Slack nenhum)
    ├── .gitignore  .venv/  README.md  LICENSE  install.sh  pyproject.toml
```

## A1. Configuração: `<data>/sec.toml`

```toml
schema = 1

[user]
name        = "Ana Exemplo"          # usado no título da seção "Minhas (<name>)"
slack_user  = "UEXAMPLE01"
timezone    = "America/Sao_Paulo"
language    = "pt-BR"                # idioma das respostas do skill

[slack]
self_dm_channel = "DEXAMPLE01"       # único canal que o guarda libera
prefix          = "sec"              # casa ^\s*sec\s*:  (sem diferenciar maiúsculas)
history_limit   = 20

[[partners]]                         # 0..n pessoas cujos itens ela só acompanha
key          = "parceiro"            # marcador no doc: "fup (parceiro)" e "(parceiro)"
display      = "Parceiro"            # seção "## Do Parceiro (só acompanhar)"
role         = "AE"

[pending_doc]                        # opcional
google_doc_id = ""                   # vazio = /sec importar desabilitado

[paths]                              # relativos a <data>; padrão abaixo
pending   = "pendencias.md"
accounts  = "knowledge/accounts.md"
clients   = "knowledge/clients"
assets    = "knowledge/clients/assets"
state     = "state"

[screenshots]
dirs = ["~/Desktop", "~/Downloads"]  # mais a pasta do `defaults read com.apple.screencapture location`
max_age_minutes = 30
```

- Lido com `tomllib` (stdlib do Python ≥ 3.11). `sec.py config check` valida o esquema: tipos, formato `U…`/`D…` dos IDs, fuso válido em `zoneinfo`, `key` único e em minúsculas.
- O skill não tem texto fixo de pessoa: os títulos de seção, os marcadores `fup (<key>)` e os nomes vêm da config.

## A2. Como o skill acha a pasta de dados
Ordem (o primeiro que existir e tiver `sec.toml` vence; o resolvido é mostrado em `sec.py where`):
1. `SEC_DATA_DIR` (variável de ambiente);
2. `CLAUDE_PROJECT_DIR` (a sessão aberta na pasta de dados, que é o caso normal);
3. `~/.config/sec/path` (uma linha com o caminho, gravada pelo `install.sh`).

Se nenhum existir: erro "pasta de dados não encontrada; rode install.sh". O skill nunca procura dados por conta própria.

## A3. Dois gits
| | git de dados (`<data>/`) | git de código (`<data>/sec/`) |
|---|---|---|
| Conteúdo | pendências, clientes, assets, estado, config, docs pessoais | skill, scripts, hooks, testes, templates, docs genéricos |
| Remote | **nunca** (`pre-push` = `exit 1`; `install.sh` falha se houver remote) | GitHub pessoal no futuro; `pre-push` exige `SEC_ALLOW_PUSH=1` + guarda de vazamento |
| Quem faz commit | `sec.py commit/undo`, **sempre** com `git -C <data>` (nunca o cwd) | ela, ao desenvolver |
| Undo | `sec.py undo` = `git -C <data> revert` do último commit `sec:`, depois `sec.db` reconstruído do `sec.sql` (A12) | não se aplica |
| `.gitignore` | `sec/`, `.venv/`, `state/tmp/`, `.team/` | `.venv/`, `__pycache__/`, `*.local.*` |

O `sec.py` recusa rodar `commit` ou `undo` se `<data>` resolver para dentro de `sec/`. É a proteção contra commitar dado no repo errado.

## A4. Guarda de vazamento (repo de código)
`hooks/leak_guard.py`, chamado pelo `pre-commit` (arquivos staged) e pelo `pre-push` (todos os commits a enviar). O `install.sh` instala os dois em `sec/.git/hooks/`.
1. **Lista de caminhos permitidos:** `skill/`, `hooks/`, `templates/`, `tests/`, `docs/`, `README.md`, `LICENSE`, `install.sh`, `pyproject.toml`, `.gitignore`, `.claude/settings.json`. Qualquer outro caminho falha.
2. **Binários:** só imagens em `tests/fixtures/` com nome `synthetic-*`; arquivo > 200 KB falha.
3. **Padrões genéricos:** IDs do Slack (`\b[UDCGWB][A-Z0-9]{8,11}\b`) exceto os que contêm `EXAMPLE` ou `TEST`; e-mails fora de `example.com`/`example.org`; IDs de Google Doc (`[A-Za-z0-9_-]{40,}`) fora de `tests/fixtures/`.
4. **Padrões da própria pessoa** (montados na hora a partir da pasta de dados resolvida, nunca gravados no repo): `user.name`, `slack_user`, `self_dm_channel`, `google_doc_id`, `partners[].key/display`, e os nomes e aliases de clientes do `accounts.md` e dos títulos `# ` de `clients/*.md`. Sem a pasta de dados (por exemplo, outra pessoa clonando o repo), só valem as regras 1–3.
5. Achado = falha com o caminho, a linha e a regra (sem imprimir o valor sensível inteiro). Não há opção de "ignorar". Corrigir é a única saída (e as regras do time proíbem `--no-verify`).
6. **pre-push:** além do guarda, falha se `SEC_ALLOW_PUSH` não for `1`. Push = decisão explícita dela, uma vez por push.

Testes: `tests/test_leak_guard.py` com um repo temporário: caminho fora da lista, ID real-like, e-mail, nome vindo de um `sec.toml` sintético, binário, push sem a variável.

## A5. "Nunca agir" (trava)
**Onde a trava mora** (achado desta rodada): o Claude Code lê o `.claude/settings.json` compartilhado **só do diretório onde a sessão começou**; o `.claude/settings.local.json` é lido **na raiz do repositório git** mesmo quando a sessão começa num subdiretório (v2.1.211+). Fonte: code.claude.com/docs/en/settings.md, via subagente. Por isso:
- O `install.sh` grava a trava em **`<data>/.claude/settings.local.json`**. Como `<data>` é um repo git, ela vale numa sessão aberta em `<data>/` ou em qualquer subpasta como `knowledge/` (spike S3 confirma).
- Conteúdo, gerado de `templates/settings.local.json.tmpl`:
  - `permissions.deny`: Slack-escrita (`slack_write_api_call`, `slack_batch_write_api_call`), escritas Google (Gmail send/draft, Calendar create/update/delete, Docs edit/create, Drive create/update/delete/permission, `google_write_api_call`), `mcp__isaac__*`, Confluence create/update, `Bash(git push*)`, `Bash(git remote add*)`.
  - Hook `PreToolUse` com matcher `mcp__slack__.*`, `onFailure: block`, que chama `python3 <repo>/hooks/slack_guard.py` (caminho absoluto, permitido pela doc).
- `slack_guard.py` resolve a pasta de dados (A2) e lê `slack.self_dm_channel`. Só libera `slack_read_api_call` + `conversations.history` + esse canal. Sem config legível, **nega tudo** (falha fechada).
- **Sessões de desenvolvimento em `sec/`:** a sessão começa num repo git próprio, então não lê a trava dos dados nem (pela leitura da doc) os skills dos dados. O repo traz `sec/.claude/settings.json` (genérico, versionado) com o mesmo `deny` e o hook em modo `--deny-all`, que nega **qualquer** chamada Slack. Para testar o skill de verdade: `install.sh --data /tmp/sec-demo --demo` cria uma pasta de dados sintética e a sessão é aberta lá.
- **Ressalva:** com a lista de `deny` no `settings.local.json`, quem apagar esse arquivo tira a trava. O `install.sh --check` (e o `sec.py where`, que roda no começo de todo `/sec`) avisa se a trava sumiu ou divergiu do template.

## A6. Skill, comandos, formato dos dados, pull e importação
Detalhe em [`CONTRACTS.md`](CONTRACTS.md) (módulos, comandos e formatos), com estas mudanças:
- **Textos e marcadores vêm da config:** a seção "Minhas (`user.name`)" e as seções "Do `<partner.display>`"; `fup (<key>)` / `(<key>)` no import do doc; prefixo `slack.prefix`; fuso `user.timezone`; canal `slack.self_dm_channel`; doc `pending_doc.google_doc_id` (sem ele, `/sec importar` diz "não configurado").
- **SKILL.md escrito em inglês** (o repo é reutilizável), com a regra "responda em `user.language`". Os exemplos no SKILL.md são genéricos ("Cliente Exemplo", "Parceiro").
- `sec.py` descobre caminhos só por `[paths]`.
- Comandos: `/sec <texto>`, `print`, `pull`, `pendente`, `feito`/`reabre`, `desfaz`, `cliente`, `importar`, `semana`, `check`, mais `where` (mostra a pasta de dados, a config e o estado da trava).
- **Schema 2:** pendências, clientes, índice, `knowledge/**` e estado ficam nas tabelas de A12; a linha abaixo continua sendo o formato de exibição e de importação do v1.
- Formato da linha de pendência (genérico): `- [ |x] #<id> <AAAA-MM-DD> (<origem>) | <conta › projeto> | <o quê> | <prazo/contexto>[ | feito AAAA-MM-DD][ | par #<id>][ | fonte <ref>]`. O dono é a seção (`user` ou um `partner`).
- Pull: filtro = `user == slack.slack_user`, sem `bot_id`, sem `subtype`, só mensagens de topo, `^\s*<prefix>\s*:` sem diferenciar maiúsculas, `ts` ainda não visto. Estado em `state/sec-state.json`. Prévia + ok. O ponteiro só avança depois que todas as notas foram decididas. O `state/tmp/` é reescrito na hora só com as candidatas e apagado no fim, em erro ou em cancelamento.
- Importação: `drive_file_get` (versão) → se igual a `gdoc.last_version`, "nenhuma mudança"; senão `docs_document_export_as_markdown` → `sec.py gdoc-parse` (riscado = `~~…~~` na linha inteira; marcadores dos parceiros) → casamento pelo modelo → prévia em 4 grupos → ok → grava `last_version` (AC-5.8). **Export `[MCP_PRIVACY_SUMMARIZED]` (AC-5.9):** reexporta com escopo menor (uma aba, ou `docs_document_get` num intervalo de parágrafos). Se ainda vier resumido: para, avisa "o doc veio resumido pelo filtro de privacidade; nada importado", não grava nem muda `last_version`. Nunca lê cache nem arquivo de resultado de ferramenta.

## A7. Testes (no repo, só sintéticos)
- `tests/fixtures/`: `sec.toml` de exemplo (`UEXAMPLE01`, `DEXAMPLE01`, parceiro "parceiro"), `pendencias.md` sintético com a mesma estrutura do real (seções do usuário e do parceiro, subseções por conta, riscados, par `fup`), dois clientes fictícios ("Acme", "Globex"), JSON de history sintético (bot com o user, sem prefixo, `SEC :`, thread, resumida, referência a arquivo) e export de doc sintético.
- `test_config.py` (esquema, resolução A2), `test_pendencias.py` (ida e volta byte a byte, ids, done/reopen = 1 linha, `check`), `test_slack_filter.py`, `test_state.py`, `test_gdoc_parse.py`, `test_guard.py` (lê o canal do `sec.toml` sintético; sem config → nega), `test_leak_guard.py`, `test_install.py` (instala numa pasta temporária duas vezes; a 2ª não muda nada).
- **Nada dela no repo.** O roteiro com as 5 mensagens reais e os casos dela vive em `<data>/acceptance/` (Parte B).

## A8. `install.sh`
`install.sh [--data <dir>] [--demo] [--check]`. Idempotente: na 2ª execução não muda nada e só reporta.
1. Confere `python3 ≥ 3.11`, `git` e `claude`; resolve `<repo>` (onde está o script) e `<data>` (padrão: diretório pai do repo).
2. **Repo de código:** `git init` se faltar; instala `pre-commit` e `pre-push` (A4); cria `.venv` e `pip install pytest`; `pytest -q`.
3. **Config:** se `<data>/sec.toml` não existir, pergunta os valores (nome, Slack user, canal do self-DM, prefixo [sec], fuso [America/Sao_Paulo], idioma [pt-BR], parceiros, doc id opcional) e grava a partir do `templates/sec.toml.example`; roda `sec.py config check`. Grava `~/.config/sec/path`. `--demo` usa valores de exemplo, sem perguntar.
4. **Pasta de dados:** `git init` se faltar; `.gitignore` a partir de `templates/gitignore-data` (garante a linha `sec/`); `pre-push` = `exit 1`; falha se houver remote. Cria `sec.sql`/`sec.db` vazios com o estado inicial (com `installed_at`) **só se faltarem** (schema 2, A12). Nunca sobrescreve dados.
5. **Skill:** symlink `<data>/.claude/skills/sec → <repo>/skill` (relativo quando o repo está dentro de `<data>`). Se já existir outro skill `sec` ali, para e mostra.
6. **Trava:** gera `<data>/.claude/settings.local.json` do template, com o caminho absoluto do `slack_guard.py`. Se o arquivo já existir com outro conteúdo, faz merge só das chaves `permissions.deny` e `hooks.PreToolUse` da ferramenta, mostra o diff e pede confirmação.
7. **Adoção de dados existentes (opcional):** se já houver arquivos, pergunta se deve adotá-los. Com "sim" e um `pendencias.md` sem ids, roda `sec.py migrate`, mostra o diff, pede ok e commita `sec: migração` no git de dados. Com "não", não toca nos arquivos.
7b. **Teste ponta a ponta sem Slack** ao final: captura sintética → listar → concluir → `desfaz`, num branch temporário do git de dados, que termina limpo (AC-12.x).
8. `--check`: só verifica (config, link, trava, remotes, hooks presentes **e executáveis**) e sai ≠ 0 se algo divergir.
8b. `--update` (depois de `git pull` no repo de código): reaplica link, trava e hooks sem tocar em nenhum dado. Se o `schema` do `sec.toml` ou do formato for menor que o da ferramenta, roda `sec.py upgrade`: prévia do diff, ok, e um commit reversível `sec: upgrade schema N→M` no git de dados. Sem upgrade, o skill recusa gravar ("rode install.sh --update").
8c. Mover ou reinstalar `sec/`: os dados não dependem do repo. `install.sh --update` refaz o link e o caminho absoluto do hook.
9. Imprime "abra `claude` em `<data>` e use `/sec`".

## A9. Riscos (da ferramenta)
| # | Risco | Mitigação |
|---|---|---|
| R1 | Dado pessoal vai parar no repo de código | Lista de caminhos permitidos + padrões genéricos + padrões da config/clientes (A4); push só com `SEC_ALLOW_PUSH=1` |
| R2 | Commit no git errado (dados no código) | `git -C <data>` sempre; recusa se `<data>` estiver dentro de `sec/` |
| R3 | A trava some (arquivo local apagado ou editado) | `sec.py where` no começo de todo `/sec` + `install.sh --check` |
| R4 | Sessão começada fora da raiz dos dados não pega a trava | `settings.local.json` na raiz git (A5); S3 confirma; `where` avisa |
| R5 | O modelo escreve fora do formato | Escrita em pendências só via `sec.py`; `check` após cada comando |
| R6 | Filtro de privacidade do MCP | Lotes pequenos, releitura de 1 mensagem, ponteiro não avança |
| R7 | Outra pessoa instala sem entender a trava | README com a seção "o que o sec nunca faz" e "como a trava funciona"; `install.sh` explica cada passo |

## A10. Spikes
| # | Pergunta | Passa | Reprova → |
|---|---|---|---|
| S1 | Imagem colada vs arrastada dá um caminho de arquivo? | Registrar qual dá | Só caminho + `print último` |
| S3 | A trava em `<data>/.claude/settings.local.json` vale para uma sessão aberta em `<data>/` **e** em `<data>/knowledge/`, também sem `/sec`: `chat.postMessage` e `gmail_message_send` negados, `search.messages` barrado pelo hook | Os 3 negados nas 2 sessões | Duplicar a trava em `settings.json` e documentar "abra sempre na raiz" |
| S4 | Numa sessão aberta em `<data>/sec/`, os skills e a trava dos dados **não** carregam e a trava de desenvolvimento carrega (`/status`, `/skills`) | Como esperado | Ajustar o layout (ex.: repo de código fora de `<data>`) |
| S5 | O skill symlinkado carrega e `${CLAUDE_SKILL_DIR}/scripts/sec.py` resolve | `/sec where` funciona | Copiar em vez de linkar (o `install.sh --update` recopia) |

## A11. Onde ficam os documentos (decidido)
- **Decidido (2026-11-23):** os documentos que descrevem a **ferramenta** (`prd.md`, `architecture.md` Parte A, `todo.md`) vão para `sec/docs/`, com os exemplos pessoais trocados por genéricos ("Cliente Exemplo", "Parceiro"). Quem reutilizar o repo precisa deles, e o guarda de vazamento (A4) prova que estão limpos.
- Fica na pasta de dados: `docs/instance.md` (Parte B: valores dela, evidências do workspace e do Slack dela, decisões), `docs/prd-instance.md` (as ACs com os exemplos reais, se a PM quiser manter), `docs/archive/` (v1, cheia de dados pessoais) e `.team/`.
- Até o repo existir (item R.1), os documentos continuam em `<data>/docs/` e `<data>/tasks/`. A mudança é o item R.6.

## A12. Armazenamento em SQLite (schema 2, run sqlite1, 2026-11-25)

Contrato exato (DDL, formato do dump, comandos, JSON): [`CONTRACTS.md`](CONTRACTS.md) §3–§4. Aqui ficam as decisões e por quê.

**Decidido com a usuária:** tudo o que o `/sec` gerencia vai para `<data>/sec.db`: pendências, clientes (pessoas, stack, projetos, seções livres, log), o índice de contas, todo o `knowledge/**/*.md` (como documentos `kb_docs`) e o estado. O `sec.toml` continua TOML. Nenhuma cópia em Markdown é mantida nem exportada. As imagens em `assets/` continuam arquivos.

### D1. O que vai para o git: `sec.sql` versionado, `sec.db` ignorado
- **Escolhido:** `sec.db` no `.gitignore`; toda escrita regrava `<data>/sec.sql`, um dump de texto determinístico com uma linha `INSERT` por registro. O git versiona o `sec.sql`; `undo` = `git revert` do último `sec:` e reconstrução do `sec.db`.
- **Alternativas:** (a) versionar o `sec.db` binário: `diff-last` vira ilegível, o `undo` reverte um blob inteiro e o guarda de vazamento não lê o conteúdo; (b) SQLite mais export em Markdown: a usuária escolheu "sem md"; seriam duas fontes da verdade; (c) só SQLite, sem git: perde o undo e o histórico, que são requisitos (A3).
- **Consequência:** o `diff-last` de um `feito` continua sendo uma linha (o `UPDATE` reescreve a linha `INSERT` daquele registro).

### D2. Dump próprio, não `iterdump()`
- **Spike (2026-11-25, Python 3.14.6, SQLite 3.53.2):** `Connection.iterdump()` grava `\r` e outros caracteres de controle crus dentro dos literais, e o formato da saída não é documentado como estável entre versões do Python. Um dumper próprio de ~40 linhas (tabelas em ordem fixa, `ORDER BY` da chave, literais com `'` dobrado, LF e TAB crus, outros controles como `||char(N)||`) fez ida e volta exata, e gerou 2.000 linhas em 7 ms.
- **Alternativa:** `iterdump()` com pós-processamento: frágil entre versões.

### D3. Sincronia `sec.db` ↔ `sec.sql` por hash, não por mtime
- O `sec.db` guarda, numa tabela que não entra no dump (`_sync`), o sha256 do `sec.sql` com que foi sincronizado. Comparando esse hash com o do arquivo e com o do dump atual, o `sec.py` sabe se quem mudou foi o git (revert, checkout), uma edição à mão no `sec.db` (com `sqlite3`), ou os dois (conflito). A tabela de estados está em CONTRACTS §4.3.
- **Alternativa:** mtime: o git não preserva mtime, e um checkout pode deixar o `sec.sql` mais velho que o banco com conteúdo mais novo.
- Leitura nunca grava arquivo: se o `sec.db` estiver velho, a leitura carrega o `sec.sql` em memória. Assim, os hooks e o `leakcheck` não mexem nos dados.
- Escrita: o dump é gravado **dentro** da transação, antes do `COMMIT`. Se o processo cair entre os dois, o `sec.sql` fica à frente e a próxima chamada reconstrói o banco a partir dele, sem perder a escrita.
- Edição à mão continua possível (antes era editar o `.md`; agora é `sqlite3 sec.db`). O `snapshot` grava o dump e commita como `chore: manual edits before sec`, como no v1. Escritas do `sec.py` recusam (`snapshot-required`) enquanto houver edição à mão não salva, para o commit `sec:` nunca misturar as duas.

### D4. Clientes: seções em ordem + linhas estruturadas, com volta ao texto
- Os arquivos reais de cliente variam: títulos de seção diferentes ("People (customer side)", "Environment / tech stack"), seções livres longas, texto antes da tabela de pessoas, tabelas com outras colunas, itens com linhas de continuação.
- **Escolhido:** um cliente é uma lista ordenada de seções. As seções `people`, `stack`, `projects` e `log` viram linhas (`people` guarda as células como array JSON alinhado com o cabeçalho daquele cliente). Qualquer seção que não caiba na gramática vira `text`, com o corpo literal. A migração só grava se a renderização de volta para Markdown bater com o arquivo original (ignorando espaços no fim da linha e linhas em branco repetidas). Se não bater, ela para com `migrate-lossy`.
- **Alternativas:** (a) colunas fixas `name, role, area, notes`: perde dados nos arquivos reais (cabeçalho `Name | Role / team | Notes | Added`); (b) o cliente inteiro como um texto: o skill perderia os comandos estruturados e voltaria a editar texto livre.
- O skill deixa de usar Edit em arquivos de cliente: escreve com `client-new`, `client-person`, `client-add`, `client-log`, `client-edit`, `client-move` e `client-section`.

### D5. Migração pela via de upgrade que já existe
- `schema` 1→2 é um passo de `upgrade` (`install.sh --update` já chama). O passo importa tudo, grava o `sec.sql`, apaga os `.md` importados e o `sec-state.json` no **mesmo** commit `sec: upgrade schema 1→2`. Desfazer esse commit traz os `.md` de volta e apaga o `sec.db`.
- Instalação nova sobre arquivos existentes usa o `migrate` (mesmo importador) e commita `sec: migração`, como no v1.
- `config.SCHEMA`, `upgrade.TOOL_SCHEMA` e `PRAGMA user_version` do banco ficam iguais a 2 (um teste garante).

### D6. Diário `DELETE`, não WAL
- O WAL cria `sec.db-wal`/`-shm` ao lado do banco. Com um único usuário e escritas pequenas, o WAL não traz ganho e acrescenta arquivos para ignorar e para o `snapshot` considerar. Os quatro nomes ficam no `.gitignore` mesmo assim.

### Tempo (base antes da mudança, 2026-11-25)
- Leituras levam de 0,08 a 0,11 s, quase tudo início do Python. `week` leva 0,19 s e `diff-last` 0,28 s, porque chamam o git. `snapshot`, `commit` e `undo` levam cerca de 2,4 s cada (git). Detalhe em `.team/runs/2026-11-25-sqlite1/evidence/baseline-timings.md`. O SQLite não deve mudar esses números de forma perceptível; o T12 mede de novo.

### Riscos novos
- **R-S1 Perda na migração:** coberto pela trava de renderização (D4) e pelos casos adversariais de CONTRACTS §5.
- **R-S2 Outras sessões que liam os `.md`:** instruções fora do `/sec` (por exemplo um `CLAUDE.md` da pasta de dados que manda ler `knowledge/*.md`) deixam de achar os arquivos depois da migração. O `install.sh --update` avisa, e o README mostra como trocar a leitura por `sec.py kb show` / `client --md`. **Decidido com a usuária (2026-11-25):** a ferramenta só avisa (somente leitura) e nunca edita o `CLAUDE.md`; `client <name> --md` imprime na saída e não grava arquivo.
- **R-S3 Edição à mão:** fica menos cômoda (`sqlite3` em vez de um editor de texto). Continua possível e é commitada à parte (D3).
