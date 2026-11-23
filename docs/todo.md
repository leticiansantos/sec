# Plano — `/sec`, secretária local (v3: código separado dos dados)

Status: **aguardando validação da usuária** (2026-11-23). Nada foi implementado.
Referências: [`prd.md`](prd.md) (`AC-x.y`) · [`architecture.md`](architecture.md) (v3; Parte A = ferramenta, Parte B = instância dela; spikes S1, S3–S5).
Versões anteriores: arquivadas na pasta de dados da primeira usuária, fora deste repo.

Convenções: cada item tem **Pronto quando** e **Depende de**. 🔀 = paralelo com os outros 🔀 da fase. `<data>` = pasta de dados da pessoa (git de dados); `<repo>` = `<data>/sec/` (git de código). Os itens **I.x** do fim são da implantação na instância dela e ficam na pasta de dados (não vão para `sec/docs`).
**Estimativa honesta:** 4–5 dias. A v2 era 2–3 dias; a separação acrescenta config, resolução da pasta, guarda de vazamento, install em duas pastas, fixtures sintéticas, README e a generalização dos docs (~1,5–2 dias).

## Fase 0 — Verificações (curtas)
- [x] **0.2** Decisões da usuária anotadas (instância, fora do repo).
- [ ] **0.1** 🔀 (não bloqueia) Pergunta L1.IAPP ao Enterprise Security.
  Pronto quando: resposta registrada em "Revisão". Depende de: —
- [ ] **0.3** 🔀 Spikes S1 (imagem colada vs arrastada), S3 (trava em `settings.local.json` vale na raiz e numa subpasta, sem `/sec`), S4 (sessão em `<data>/sec/` não carrega skill nem trava dos dados) e S5 (skill symlinkado + `${CLAUDE_SKILL_DIR}`), numa pasta descartável com dois gits aninhados.
  Pronto quando: resultados em `architecture.md §A10`; pasta apagada. Depende de: —

## Fase R — Repositório de código e separação
- [ ] **R.1** `git init` em `<repo>`, com a estrutura da A0 vazia, `.gitignore`, `LICENSE` **MIT** (decidido) e `pyproject.toml` (Python ≥ 3.11, pytest como extra de dev). Nenhum remote.
  Pronto quando: `git -C sec log` tem 1 commit; `git -C sec remote -v` está vazio. Depende de: —
- [ ] **R.2** `git init` em `<data>`, com `.gitignore` (`sec/`, `.venv/`, `state/tmp/`, `.team/`) + `pre-push` com `exit 1`; commit inicial dos arquivos atuais sem mudanças.
  Pronto quando: `git status` em `<data>` não mostra `sec/`; `git push` falha; `git -C sec status` continua independente. Depende de: R.1
- [ ] **R.3** 🔀 `hooks/leak_guard.py` + `pre-commit`/`pre-push` (A4) + `sec.py leakcheck` (conteúdo atual **e** histórico, `git log -p`) + `tests/test_leak_guard.py` (AC-14.x).
  Pronto quando: os testes passam (caminho fora da lista, ID tipo Slack real, e-mail, nome vindo de um `sec.toml` sintético, nome de cliente vindo de um `accounts.md` sintético, binário, push sem `SEC_ALLOW_PUSH=1`, e a liberação valendo só para aquele push; um valor plantado num commit antigo é achado pelo `leakcheck`; a mensagem de falha mostra caminho, linha e regra, mas nunca o valor sensível inteiro (AC-14.7)); um commit real com `pendencias.md` copiado para dentro de `sec/` é recusado. Depende de: R.1
- [ ] **R.4** 🔀 Config: `templates/sec.toml.example`, `sec.py config check`, `sec.py where` (resolução A2: `SEC_DATA_DIR` → `CLAUDE_PROJECT_DIR` → `~/.config/sec/path`) + `tests/test_config.py`.
  Pronto quando: os testes cobrem as 3 fontes, a ordem de precedência, config ausente, config inválida (ID mal formado, fuso inexistente, `key` repetido) e a recusa quando `<data>` cai dentro de `sec/`. Depende de: R.1
- [ ] **R.5** 🔀 Fixtures sintéticas (AC-13.x) em `tests/fixtures/`: `sec.toml` (UEXAMPLE01/DEXAMPLE01, parceiro "parceiro"), `pendencias.md` com a mesma estrutura do real, clientes "Acme" e "Globex", history do Slack sintético, export de doc sintético.
  Pronto quando: `sec.py leakcheck` limpo sobre o repo inteiro; as fixtures reproduzem cada caso da A7; **teste de reuso**: `install.sh --data /tmp/outra-pessoa` com o `sec.toml` de outra pessoa fictícia, sem parceiros e com prefixo `nota`, passa no teste ponta a ponta. Depende de: R.3
- [ ] **R.6** Generalizar e mover os docs da ferramenta para `<repo>/docs/` (PRD com exemplos genéricos, feito pela PM; `architecture.md` Parte A; `todo.md`). A Parte B vira `<data>/docs/instance.md`, e o `docs/archive/` fica nos dados.
  Pronto quando: `sec.py leakcheck` limpo sobre `sec/docs/` (G17); os links entre docs funcionam; `<data>/docs/` tem só `instance.md`, `prd-instance.md` (se a PM mantiver) e `archive/`. Depende de: R.3, e o PRD genérico da PM

## Fase 1 — Núcleo (`sec.py`, testado com as fixtures)
- [ ] **1.2** Trava nas duas pastas (AC-11.9/11.10, G16): `templates/settings.local.json.tmpl` + `hooks/slack_guard.py` (lê o canal do `sec.toml`; sem config nega tudo; `--deny-all` para desenvolvimento) + `sec/.claude/settings.json` de desenvolvimento.
  Pronto quando: `tests/test_guard.py` passa (só history no canal da config; write, outro canal, `search.messages`, JSON quebrado e config ausente negados) e `tests/test_settings.py` confere a lista `deny` (Slack-escrita e escritas Google); S3 e S4 confirmados. Depende de: R.4, 0.3
- [ ] **1.3** 🔀 Pendências: parse/render, `next-id`, `add`, `done`, `reopen`, `edit`, `list`, `counts`, `check`, com títulos de seção vindos da config e **0..N seções de parceiros** (G12).
  Pronto quando: `tests/test_pendencias.py` passa nas fixtures (ida e volta byte a byte, 1 linha por `done`/`reopen`, `check` acusa linha quebrada, fixtures com 0, 1 e 2 parceiros e `list` com uma seção por parceiro). Depende de: R.4, R.5
- [ ] **1.4** `sec.py migrate`: numera um `pendencias.md` sem ids e converte a seção do parceiro; os pares vêm de um `links-seed.txt` na pasta de dados.
  Pronto quando: o teste com a fixture passa (contagens esperadas da fixture; par ligado nos dois sentidos; uma 2ª execução é no-op). Depende de: 1.3
- [ ] **1.5** 🔀 `commit`, `undo`, `diff-last`, `week`, sempre com `git -C <data>`.
  Pronto quando: os testes num repo temporário cobrem commit de edição manual antes do `sec:`, undo de um lote, recusa por conflito, recusa se `<data>` estiver dentro de `sec/`, e `week`. Depende de: R.4
- [ ] **1.6** `install.sh` (A8), com `--data`, `--demo` e `--check`, + `tests/test_install.py`.
  Pronto quando: `tests/test_install.py` numa pasta temporária mostra que (AC-12.x):
  - a 1ª execução pergunta e grava o `sec.toml` (com `schema`);
  - a 2ª não muda nada;
  - dados existentes nunca são sobrescritos;
  - adotar arquivos existentes é opcional (pergunta; `migrate` só com sim);
  - ao final roda `--check` + um teste ponta a ponta **sem Slack** (captura → listar → concluir → `desfaz`) que deixa o git de dados limpo;
  - apagar a trava faz `--check` sair ≠ 0, e hook ausente ou sem `+x` também (AC-14.8);
  - sem `python3 ≥ 3.11`, `git` ou `claude` no PATH, o install para com mensagem clara (AC-12.1);
  - pasta de dados com remote faz o install falhar (AC-12.5);
  Medida manual: instalação limpa seguindo o README ≤ 15 min, anotada em "Revisão" (AC-12.6).
  `shellcheck` limpo. Depende de: R.2, R.3, R.4, 1.2, 1.4, 1.5

## Fase 2 — Skill e comandos básicos
- [ ] **2.1** `skill/SKILL.md` (em inglês, responde em `user.language`; exemplos genéricos): regras, roteamento e checklist por comando; `/sec where` primeiro em todo comando.
  Pronto quando: `/sec pendente` numa pasta `--demo` lista as seções do usuário e do parceiro na ordem certa, sem gravar; `/sec where` mostra a pasta, a config e a trava. Depende de: 1.3, 1.6, 0.3 (S5)
- [ ] **2.2** Captura por texto (pendência, cliente ou as duas; aliases; contraparte ≠ cliente; 1 pergunta; duplicata; prazo absoluto; cliente novo também no `accounts.md`).
  Pronto quando: os casos genéricos do roteiro de demonstração (`<repo>/tests/demo-script.md`, com Acme/Globex) passam numa pasta `--demo`, incluindo uma nota `sec:` com instrução, que vira no máximo pendência (G18). Depende de: 2.1
- [ ] **2.3** `feito`, `reabre`, frase livre com candidatos, `desfaz`.
  Pronto quando: o roteiro de demonstração cobre concluir por id, frase casando 2 itens, reabrir e desfazer. Depende de: 2.1, 1.5
- [ ] **2.4** 🔀 `cliente` e `semana`.
  Pronto quando: o roteiro de demonstração cobre cliente com e sem dados, e semana com e sem pendências. Depende de: 2.1

## Fase 3 — Print, correção, Slack, Doc
- [ ] **3.1** `print <caminho|último>`, com aviso para imagem colada sem caminho. Pronto quando: o roteiro de demonstração com imagens sintéticas passa, inclusive um print parcialmente ilegível (espera `[ilegível]`) e um print com instrução dentro (guardado como conteúdo, nada executado) (G18). Depende de: 2.2, 0.3 (S1)
- [ ] **3.2** Correção em contexto e entre sessões. Pronto quando: o roteiro de demonstração cobre a correção na mesma sessão, numa sessão nova e "move para outro cliente". Depende de: 3.1, 2.3
- [ ] **3.3** `slack-filter`, estado e passo do pull (prefixo, canal e user vindos da config).
  Pronto quando: `test_slack_filter.py` e `test_state.py` passam (bot com o user da pessoa, sem prefixo, prefixo configurável com maiúsculas e espaços, thread, `ts` repetido, resumida, referência a arquivo; ponteiro só avança depois que todas as notas foram decididas e para antes da 1ª bloqueada; 1º pull desde `installed_at` ou `desde`; falha de leitura não grava; limpeza do `state/tmp/`; `ts` → fuso da config). Depende de: 2.2, 1.2
- [ ] **3.4** `gdoc-parse` + importação (marcadores dos parceiros vindos da config; sem `google_doc_id` = "não configurado").
  Pronto quando: `test_gdoc_parse.py` passa (incluindo o conflito de edição à mão e 0..N parceiros); `test_state.py` cobre o `last_version` gravado e uma versão maior reabrindo a prévia (AC-5.8, G19); o roteiro cobre o export devolvido como `[MCP_PRIVACY_SUMMARIZED]` (simulado), que reduz o escopo e, persistindo, para sem gravar nem mudar `last_version` (AC-5.9, G20); uma importação de export sintético mostra a prévia em 4 grupos, e a 2ª diz "nenhuma mudança". Depende de: 2.3, 1.4

## Fase 4 — Fecho
- [ ] **4.2** 🔀 `README.md` para outra pessoa: o que é, o que nunca faz, requisitos (Claude Code, Slack MCP, Google MCP opcional), `install.sh`, o `sec.toml` explicado, como a trava funciona e como verificá-la (`--check`, `/sec where`), como desenvolver (`--demo`, sessão em `sec/`), e privacidade (o guarda de vazamento e por que nunca usar `--no-verify`).
  Pronto quando: uma instalação `--demo` do zero, seguindo só o README, funciona; `sec.py leakcheck` limpo. Depende de: 1.6, 2.1
- [ ] **4.5** Atualização mínima (AC-12.10, G22): `install.sh --update` + `sec.py upgrade` (A8, 8b), guiados pelo `schema` do `sec.toml` e do formato.
  Pronto quando: `tests/test_upgrade.py` mostra que um `git pull` simulado do código seguido de `--update` não altera nenhum arquivo de dados; mover `sec/` para outro caminho e rodar `--update` refaz link e hook com os dados intactos (`git status` limpo) (AC-13.4); um formato `schema=1` com a ferramenta em `schema=2` (sintético) mostra a prévia, grava só com ok num commit `sec: upgrade` que `desfaz` reverte, e sem upgrade o skill recusa gravar. Depende de: 1.6
- [ ] **4.4** (só com OK explícito dela) Criar o repo GitHub **privado** na conta pessoal dela, `git remote add` e o 1º push com `SEC_ALLOW_PUSH=1`.
  Pronto quando: ela aprovou o nome (visibilidade privada já decidida), `sec.py leakcheck` está limpo e o push foi feito por ela. Depende de: R.6, 4.2

## Dependências e paralelismo
```
R.1 ─┬─ R.2 ──────────────────────────────┐
     ├─ R.3 ─┬─ R.5 ─┐                     │
     │       └───────┼─ R.6 (+ PRD da PM)  │
     └─ R.4 ─────────┼─ 1.3 ─ 1.4 ─────────┤
0.3 ──────── 1.2 ────┤   1.5 ──────────────┼─ 1.6 ─ 2.1 ─┬─ 2.2 ─┬─ 3.1 ─ 3.2 ─┐
                     │                     │             ├─ 2.3 ─┼─ 3.4 ───────┘
                     │                     │             ├─ 2.4  └─ 3.3 ───────┘
                     │                     │             └─ 4.2 ─ 4.4 (OK dela)
0.1 corre à parte
```

## Definição de pronto
- Todos os itens marcados com a evidência do "Pronto quando".
- `<repo>` não contém nenhum valor pessoal: `sec.py leakcheck` limpo, e nenhuma string de `<data>/sec.toml` ou de nome de cliente aparece em `git -C sec log -p`.
- `install.sh --demo` numa pasta vazia e `install.sh` na pasta dela funcionam, e a 2ª execução não muda nada.
- A trava vale em toda sessão aberta na pasta de dados ou numa subpasta (S3); a sessão em `sec/` não fala com o Slack (S4).
- A aceitação da primeira usuária (itens de implantação, na pasta de dados) passa, e o undo vive só no git de dados.

## Pós-MVP
- Transcrições locais como fonte do `/sec cliente`; áudio (só com transcrição local aprovada); eval em lote com `claude -p`. (A atualização mínima entrou no backlog como 4.5.)

## Revisão
_(preencher ao final de cada fase)_
