#!/usr/bin/env bash
# install.sh: set up (or verify) the /sec assistant on this machine.
#
#   install.sh [--data DIR] [--demo] [--check] [options]
#
# Safe to run again: a second run changes nothing and only reports. It never
# overwrites data files, never adds a git remote and never pushes.
#
#   --data DIR          data folder (default: the parent of this repo)
#   --demo              synthetic data and example values, no questions. Writes
#                       ~/.config/sec/path only if it does not exist yet; otherwise it leaves it
#                       alone and prints the `export SEC_DATA_DIR=...` line to use
#   --update            after a `git pull` or after moving the repo: redo the hook links, the skill
#                       link and the lock, and upgrade the data format (preview + confirmation).
#                       Never changes any data file otherwise.
#   --check             only verify (config, hooks, skill link, lock, remotes); exit 1
#                       if anything differs. Writes nothing.
#   --yes               answer yes to confirmations (needed when not on a terminal)
#   --adopt | --no-adopt   number an existing pendencias.md (default: ask)
#   --legacy-date YYYY-MM-DD  when adopting: date for old items that have none (default: today)
#   --legacy-origin A|D|S|P   when adopting: origin for old items that have none (default: A)
#   --skip-venv         do not create .venv or install pytest
#   --skip-tests        do not run pytest
#   --name N --slack-user U --dm-channel D --language pt-BR|en --timezone TZ
#   --prefix P --doc-id ID --partner KEY:DISPLAY[:ROLE]   answers for the config questions
#   -h, --help          this text
#
# Exit codes: 0 ok, 1 a check or the tests failed, 2 usage or environment error.
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
SEC_PY_REL=skill/scripts/sec.py

DATA=""
DEMO=0
CHECK=0
UPDATE=0
YES=0
ADOPT=""
LEGACY_ARGS=()
SKIP_VENV=0
SKIP_TESTS=0
NAME=""
SLACK_USER=""
DM_CHANNEL=""
LANGUAGE=""
TIMEZONE=""
PREFIX=""
DOC_ID=""
PARTNERS=()
LANG_SEC=pt-BR
PY=""
FAILS=0

# ------------------------------------------------------------------ helpers

say() { # say "texto pt-BR" "text en"
  if [ "$LANG_SEC" = en ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi
}

die() { # die "pt" "en"
  if [ "$LANG_SEC" = en ]; then printf 'install: %s\n' "$2" >&2; else printf 'install: %s\n' "$1" >&2; fi
  exit 2
}

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; }

confirm() { # confirm "pt" "en": 0 = yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || return 1
  local reply
  if [ "$LANG_SEC" = en ]; then printf '%s [y/N] ' "$2"; else printf '%s [s/N] ' "$1"; fi
  read -r reply || return 1
  case $reply in [sSyY]*) return 0 ;; *) return 1 ;; esac
}

ask() { # ask VAR "pt" "en" default: keep a value given as an option, else ask
  local var=$1 current default=$4 reply
  current=${!var:-}
  [ -n "$current" ] && return 0
  if [ "$DEMO" = 1 ]; then printf -v "$var" '%s' "$default"; return 0; fi
  if [ ! -t 0 ]; then
    [ -n "$default" ] && { printf -v "$var" '%s' "$default"; return 0; }
    die "valor obrigatório ausente: $var (use as opções ou rode num terminal)" \
        "missing required value: $var (use the options or run on a terminal)"
  fi
  if [ "$LANG_SEC" = en ]; then printf '%s%s: ' "$3" "${default:+ [$default]}"; else printf '%s%s: ' "$2" "${default:+ [$default]}"; fi
  read -r reply || reply=""
  printf -v "$var" '%s' "${reply:-$default}"
  [ -n "${!var}" ] || die "valor obrigatório: $var" "required value: $var"
}

find_python() {
  local c
  for c in python3 python3.14 python3.13 python3.12 python3.11; do
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY=$(command -v "$c")
      return 0
    fi
  done
  return 1
}

sec() { "$PY" "$REPO/$SEC_PY_REL" "$@"; }
secd() { sec --data "$DATA" "$@"; }

json_get() { # json_get KEY < json
  "$PY" -c 'import json, sys
v = json.load(sys.stdin).get(sys.argv[1])
print("" if v is None else v)' "$1"
}

json_counts() { # json_counts KEY < json: "items=3 clients=2 ..." from the integer values of an object
  "$PY" -c 'import json, sys
d = json.load(sys.stdin).get(sys.argv[1]) or {}
print(" ".join(f"{k}={v}" for k, v in d.items() if isinstance(v, int) and not isinstance(v, bool)))' "$1"
}

has_legacy_md() { # 0 when the data folder still holds v1 Markdown data (pending file or knowledge docs)
  [ -f "$DATA/$(sec_path pending)" ] && return 0
  [ -d "$DATA/knowledge" ] || return 1
  [ -n "$(find "$DATA/knowledge" -name '*.md' -type f -not -path '*/assets/*' -print -quit)" ]
}

warn_old_paths() { # read-only: tell the person which CLAUDE.md lines still name the removed md files
  local f hits any=0
  for f in "$DATA/CLAUDE.md" "$DATA/CLAUDE.local.md"; do
    [ -f "$f" ] || continue
    hits=$(grep -nE 'pendencias\.md|knowledge/' "$f" | head -n 10 || true)
    [ -n "$hits" ] || continue
    if [ "$any" = 0 ]; then
      say "aviso: estes arquivos ainda citam os .md removidos (o sec não os altera). Troque por: sec.py kb show <caminho>, sec.py client <nome> --md, sec.py list --all"           "warning: these files still mention the removed .md files (sec does not edit them). Use instead: sec.py kb show <path>, sec.py client <name> --md, sec.py list --all" >&2
      any=1
    fi
    printf '%s\n' "$hits" | sed "s|^|  $(basename "$f"):|" >&2
  done
}

relpath() { "$PY" -c 'import os, sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$1" "$2"; }

gitd() { # git in the data folder, with a fallback identity only when none is set
  local args=()
  [ -n "$(git -C "$DATA" config user.name 2>/dev/null || true)" ] || args+=(-c user.name=sec)
  [ -n "$(git -C "$DATA" config user.email 2>/dev/null || true)" ] || args+=(-c user.email=sec@localhost)
  git -C "$DATA" ${args[@]+"${args[@]}"} "$@"
}

config_language() {
  "$PY" -c 'import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    print(tomllib.load(fh).get("user", {}).get("language", "pt-BR"))' "$DATA/sec.toml" 2>/dev/null || echo pt-BR
}

code_hooks_dir() { # <git common dir>/hooks of the code repo, absolute
  local common
  common=$(git -C "$REPO" rev-parse --git-common-dir)
  case $common in /*) ;; *) common=$REPO/$common ;; esac
  common=$(cd "$common" && pwd -P)
  printf '%s/hooks\n' "$common"
}

DATA_PREPUSH_MARK="sec: the data repository never pushes"

# -------------------------------------------------------------------- steps

check_env() {
  find_python || die "python3 >= 3.11 não encontrado" "python3 >= 3.11 not found"
  command -v git >/dev/null 2>&1 || die "git não encontrado" "git not found"
  if ! command -v claude >/dev/null 2>&1; then
    say "aviso: o comando 'claude' não está no PATH (instale o Claude Code para usar /sec)." \
        "warning: 'claude' is not on PATH (install Claude Code to use /sec)."
  fi
}

resolve_data() {
  [ -n "$DATA" ] || DATA=$(dirname "$REPO")
  case $DATA in "~"|"~/"*) DATA=$HOME${DATA#"~"} ;; esac
  case $DATA in /*) ;; *) DATA=$PWD/$DATA ;; esac
  DATA=$("$PY" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$DATA")
  case $DATA/ in "$REPO"/*) die "a pasta de dados não pode ficar dentro do repositório de código" \
                                 "the data folder must not be inside the code repository" ;; esac
}

setup_code_repo() {
  # its own git root: a parent repo (the data folder) must not be mistaken for it
  if [ "$(git -C "$REPO" rev-parse --show-toplevel 2>/dev/null || true)" != "$REPO" ]; then
    git -C "$REPO" init -q -b main
    say "repositório de código: git init" "code repo: git init"
  fi
  chmod +x "$REPO/hooks/pre-commit" "$REPO/hooks/pre-push" "$REPO/hooks/leak_guard.py" \
           "$REPO/hooks/slack_guard.py"
  local hooks h link target
  hooks=$(code_hooks_dir)
  mkdir -p "$hooks"
  for h in pre-commit pre-push; do
    link=$hooks/$h
    target=$(relpath "$REPO/hooks/$h" "$hooks")
    if [ -L "$link" ] && [ "$(readlink "$link")" = "$target" ]; then
      continue
    elif [ "$UPDATE" = 1 ] && [ -L "$link" ] &&
         [ "$(basename "$(readlink "$link")")" = "$h" ] &&
         [ "$(basename "$(dirname "$(readlink "$link")")")" = hooks ]; then
      ln -sfn "$target" "$link"   # our link, and the repo was moved
    elif [ -e "$link" ] || [ -L "$link" ]; then
      die "já existe um hook $h diferente em $hooks; mova-o e rode de novo" \
          "a different $h hook already exists in $hooks; move it away and run again"
    else
      ln -s "$target" "$link"
    fi
    say "hook instalado: $h" "hook installed: $h"
  done
}

setup_venv() {
  [ "$SKIP_VENV" = 0 ] || return 0
  if [ ! -x "$REPO/.venv/bin/python" ]; then
    "$PY" -m venv "$REPO/.venv"
  fi
  if ! "$REPO/.venv/bin/python" -c 'import pytest' 2>/dev/null; then
    "$REPO/.venv/bin/python" -m pip install -q pytest || {
      say "não foi possível instalar o pytest (sem rede?). Nada foi gravado nos dados; rode de novo online ou use --skip-venv." \
          "could not install pytest (offline?). Nothing was written to the data; run again online or use --skip-venv."
      exit 1
    }
  fi
  if [ "$SKIP_TESTS" = 0 ]; then
    say "rodando os testes..." "running the tests..."
    (cd "$REPO" && ./.venv/bin/python -m pytest -q) || {
      say "os testes falharam; nada mais foi instalado." "tests failed; nothing else was installed."
      exit 1
    }
  fi
}

setup_config() {
  if [ -f "$DATA/sec.toml" ]; then
    LANG_SEC=$(config_language)
    return 0
  fi
  if [ "$DEMO" = 1 ]; then
    if [ -n "$(ls -A "$DATA" 2>/dev/null)" ]; then
      die "--demo precisa de uma pasta de dados vazia ou nova" "--demo needs an empty or new data folder"
    fi
    cp -R "$REPO/tests/fixtures/data/." "$DATA/"
    DEMO_SEEDED=1
    say "dados de demonstração copiados (sintéticos)" "demo data copied (synthetic)"
    LANG_SEC=$(config_language)
    return 0
  fi
  ask LANGUAGE "Idioma (pt-BR ou en)" "Language (pt-BR or en)" pt-BR
  LANG_SEC=$LANGUAGE
  ask NAME "Seu nome" "Your name" ""
  ask SLACK_USER "Seu ID de usuário do Slack (começa com U)" "Your Slack user ID (starts with U)" ""
  ask DM_CHANNEL "ID do canal do seu DM consigo mesma (começa com D)" "ID of your DM with yourself (starts with D)" ""
  ask TIMEZONE "Fuso horário" "Time zone" America/Sao_Paulo
  ask PREFIX "Prefixo das notas no Slack" "Slack note prefix" sec
  if [ ${#PARTNERS[@]} -eq 0 ] && [ -t 0 ]; then
    local reply
    while :; do
      if [ "$LANG_SEC" = en ]; then printf 'Partner (KEY:DISPLAY[:ROLE], empty to finish): '; else printf 'Parceiro (CHAVE:NOME[:PAPEL], vazio para terminar): '; fi
      read -r reply || reply=""
      [ -n "$reply" ] || break
      PARTNERS+=("$reply")
    done
  fi
  local args=(--name "$NAME" --slack-user "$SLACK_USER" --dm-channel "$DM_CHANNEL"
              --timezone "$TIMEZONE" --language "$LANGUAGE" --prefix "$PREFIX" --doc-id "$DOC_ID")
  local p
  for p in ${PARTNERS[@]+"${PARTNERS[@]}"}; do args+=(--partner "$p"); done
  secd config init "${args[@]}" >/dev/null || die "configuração inválida (veja a mensagem acima)" \
                                                  "invalid configuration (see the message above)"
  secd config check >/dev/null || die "sec.toml com problemas" "sec.toml has problems"
  say "sec.toml criado" "sec.toml created"
}

write_pointer() {
  local ptr=$HOME/.config/sec/path
  if [ "$DEMO" = 1 ]; then
    # A demo never takes over a pointer that already exists.
    if [ -s "$ptr" ] && [ "$(cat "$ptr")" != "$DATA" ]; then
      say "~/.config/sec/path já aponta para outra pasta e foi mantido. Para usar a demo, rode antes de abrir o claude:" \
          "~/.config/sec/path already points to another folder and was left alone. To use the demo, run before opening claude:"
      printf '  export SEC_DATA_DIR=%q\n' "$DATA"
      return 0
    fi
  fi
  if [ -f "$ptr" ] && [ "$(cat "$ptr")" = "$DATA" ]; then return 0; fi
  if [ -s "$ptr" ] && ! confirm "~/.config/sec/path aponta para outra pasta ($(cat "$ptr")). Trocar para $DATA?" \
                                  "~/.config/sec/path points to another folder ($(cat "$ptr")). Switch it to $DATA?"; then
    say "ponteiro mantido; abra o claude na pasta de dados ou use SEC_DATA_DIR" \
        "pointer left as it is; open claude in the data folder or use SEC_DATA_DIR"
    return 0
  fi
  mkdir -p "$(dirname "$ptr")"
  printf '%s\n' "$DATA" >"$ptr"
  say "ponteiro gravado em ~/.config/sec/path" "pointer written to ~/.config/sec/path"
}

ensure_gitignore() { # prints 1 when .gitignore changed
  local gi=$DATA/.gitignore line changed=0 rel
  [ -f "$gi" ] || { : >"$gi"; changed=1; }
  # a last line without a newline would glue to the first line we append
  if [ -s "$gi" ] && [ -n "$(tail -c 1 "$gi")" ]; then printf '\n' >>"$gi"; changed=1; fi
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    grep -qxF -- "$line" "$gi" || { printf '%s\n' "$line" >>"$gi"; changed=1; }
  done <"$REPO/templates/gitignore-data"
  case $REPO/ in
    "$DATA"/*)
      rel=$(relpath "$REPO" "$DATA")/
      grep -qxF -- "$rel" "$gi" || { printf '%s\n' "$rel" >>"$gi"; changed=1; }
      ;;
  esac
  echo "$changed"
}

ensure_data_guard() { # no remote, and a pre-push hook that always refuses
  if [ -n "$(git -C "$DATA" remote)" ]; then
    die "a pasta de dados tem um remote git; o sec nunca envia dados. Remova-o." \
        "the data folder has a git remote; sec never pushes data. Remove it."
  fi
  local hook=$DATA/.git/hooks/pre-push
  if [ -e "$hook" ] && ! grep -qF "$DATA_PREPUSH_MARK" "$hook"; then
    die "já existe um pre-push diferente na pasta de dados" "a different pre-push already exists in the data folder"
  fi
  if [ ! -x "$hook" ] || ! grep -qF "$DATA_PREPUSH_MARK" "$hook"; then
    printf '#!/bin/sh\necho "%s" >&2\nexit 1\n' "$DATA_PREPUSH_MARK" >"$hook"
    chmod +x "$hook"
  fi
}

setup_data() {
  local fresh=0 changed created
  if [ ! -e "$DATA/.git" ]; then
    git -C "$DATA" init -q -b main
    fresh=1
    say "pasta de dados: git init" "data folder: git init"
  fi
  ensure_data_guard
  if [ "$fresh" = 0 ] && gitd rev-parse --verify -q HEAD >/dev/null; then
    if [ -e "$DATA/.git/MERGE_HEAD" ] || [ -d "$DATA/.git/rebase-merge" ] || [ -d "$DATA/.git/rebase-apply" ] ||
       ! git -C "$DATA" symbolic-ref -q HEAD >/dev/null; then
      die "a pasta de dados está no meio de um merge/rebase ou com HEAD solto; resolva e rode de novo" \
          "the data folder is mid-merge/rebase or on a detached HEAD; resolve it and run again"
    fi
  fi
  changed=$(ensure_gitignore)
  local pend_before=0
  # files just seeded by --demo count as new, so the end-to-end test runs
  if [ "${DEMO_SEEDED:-0}" = 0 ] && has_legacy_md; then pend_before=1; fi
  local scaf code
  if ! scaf=$(secd scaffold 2>&1); then
    code=$(printf '%s' "$scaf" | json_get error 2>/dev/null || true)
    if [ "$code" = upgrade-required ]; then
      die "a pasta de dados está num formato antigo; rode: install.sh --update" \
          "the data folder is in an older format; run: install.sh --update"
    fi
    printf '%s\n' "$scaf" >&2
    exit 2
  fi
  created=$(printf '%s' "$scaf" | "$PY" -c 'import json, sys; print("\n".join(json.load(sys.stdin)["created"]))')
  if [ "$fresh" = 1 ] || ! gitd rev-parse --verify -q HEAD >/dev/null; then
    gitd add -A
    gitd commit -q -m "chore: install sec"
    say "primeiro commit na pasta de dados" "first commit in the data folder"
  elif [ "$changed" = 1 ] || [ -n "$created" ]; then
    local files=(.gitignore) f
    while IFS= read -r f; do [ -n "$f" ] && files+=("$f"); done <<<"$created"
    gitd add -- "${files[@]}"
    gitd commit -q -m "chore: update sec install files" -- "${files[@]}"
  fi
  PEND_EXISTED=$pend_before
}

sec_path() { # sec_path KEY: a [paths] entry from the config
  "$PY" -c 'import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    cfg = tomllib.load(fh)
d = {"pending": "pendencias.md"}
print(cfg.get("paths", {}).get(sys.argv[2], d.get(sys.argv[2], "")))' "$DATA/sec.toml" "$1"
}

adopt_existing() {
  [ "${PEND_EXISTED:-0}" = 1 ] || return 0
  local out changed code msg
  if ! out=$(secd migrate --dry-run ${LEGACY_ARGS[@]+"${LEGACY_ARGS[@]}"} 2>&1); then
    # Never hide why adoption failed: the person must see it (nothing was written).
    code=$(printf '%s' "$out" | json_get error 2>/dev/null || true)
    msg=$(printf '%s' "$out" | json_get message 2>/dev/null || true)
    [ -n "$code" ] || { code=migrate-failed; msg=$out; }
    if [ "$ADOPT" = yes ]; then
      die "não consegui importar os dados existentes ($code: $msg); nada foi alterado" \
          "could not import the existing data ($code: $msg); nothing was changed"
    fi
    say "aviso: dados existentes não importados ($code: $msg); nada foi alterado" \
        "warning: existing data not imported ($code: $msg); nothing was changed" >&2
    return 0
  fi
  changed=$(printf '%s' "$out" | json_get changed)
  [ "$changed" = True ] || return 0
  printf '%s\n' "$(printf '%s' "$out" | json_get diff)"
  say "Serão importados: $(printf '%s' "$out" | json_counts imported)" \
      "To be imported: $(printf '%s' "$out" | json_counts imported)"
  if [ "$ADOPT" = yes ] || { [ -z "$ADOPT" ] && confirm "Importar os dados em Markdown existentes para o sec.db (os .md são removidos no commit; o histórico git os guarda)?" "Import the existing Markdown data into sec.db (the .md files are removed in the commit; git history keeps them)?"; }; then
    secd snapshot >/dev/null   # hand edits get their own commit, so undo cannot revert them
    secd migrate ${LEGACY_ARGS[@]+"${LEGACY_ARGS[@]}"} >/dev/null
    secd commit "sec: migração" >/dev/null
    ADOPTED=1
    say "dados importados para o sec.db e commitados" "data imported into sec.db and committed"
    warn_old_paths
  else
    say "dados em Markdown existentes mantidos como estão" "existing Markdown data left as it is"
  fi
}

setup_link() {
  local dir=$DATA/.claude/skills link target
  link=$dir/sec
  mkdir -p "$dir"
  if [ -L "$link" ] && [ "$(cd "$link" 2>/dev/null && pwd -P)" = "$REPO/skill" ]; then return 0; fi
  if [ "$UPDATE" = 1 ] && [ -L "$link" ]; then
    rm "$link"   # a symlink only: the repo moved, so redo it
  elif [ -e "$link" ] || [ -L "$link" ]; then
    die "já existe outro skill 'sec' em $link; remova-o ou ajuste-o" \
        "another 'sec' skill already exists at $link; remove or fix it"
  fi
  case $REPO/ in
    "$DATA"/*) target=$(relpath "$REPO/skill" "$dir") ;;
    *) target=$REPO/skill ;;
  esac
  ln -s "$target" "$link"
  say "skill ligado: $link" "skill linked: $link"
}

setup_lock() {
  local out changed lockfile
  out=$(secd lock apply)
  changed=$(printf '%s' "$out" | json_get changed)
  [ "$changed" = True ] || return 0
  lockfile=$(printf '%s' "$out" | json_get path)
  if [ -f "$lockfile" ]; then
    say "A trava existente será mesclada (só permissions.deny e hooks.PreToolUse). Diferença:" \
        "The existing lock file will be merged (only permissions.deny and hooks.PreToolUse). Diff:"
    printf '%s' "$out" | json_get diff
    confirm "Aplicar?" "Apply?" || die "trava não aplicada" "lock not applied"
  fi
  secd lock apply --write >/dev/null
  say "trava gravada em $lockfile" "lock written to $lockfile"
}

run_selftest() {
  if [ "${PEND_EXISTED:-0}" = 1 ] && [ "${ADOPTED:-0}" = 0 ]; then
    say "teste ponta a ponta pulado: os dados em Markdown existentes não foram importados." \
        "end-to-end test skipped: the existing Markdown data was not imported."
    return 0
  fi
  if ! secd check >/dev/null 2>&1; then
    say "teste ponta a ponta pulado: os dados ainda não estão no formato do sec (importe-os)." \
        "end-to-end test skipped: the data is not in the tool's format yet (import it)."
    return 0
  fi
  local out
  out=$(secd selftest) || {
    say "o teste ponta a ponta falhou: $out" "the end-to-end test failed: $out"
    exit 1
  }
  say "teste ponta a ponta ok" "end-to-end test ok"
}

update_schema() {
  local out from to diff
  if ! out=$(secd upgrade --dry-run 2>&1); then
    printf '%s\n' "$out" >&2
    exit 2
  fi
  from=$(printf '%s' "$out" | json_get from)
  to=$(printf '%s' "$out" | json_get to)
  diff=$(printf '%s' "$out" | json_get diff)
  if [ "$from" = "$to" ] && [ -z "$diff" ]; then
    say "formato dos dados já está na versão $to" "data format is already at version $to"
    return 0
  fi
  say "O formato dos dados vai de $from para $to. Diferença:" "The data format goes from $from to $to. Diff:"
  printf '%s\n' "$diff"
  say "Serão importados: $(printf '%s' "$out" | json_counts summary)" \
      "To be imported: $(printf '%s' "$out" | json_counts summary)"
  confirm "Aplicar o upgrade?" "Apply the upgrade?" || die "upgrade não aplicado" "upgrade not applied"
  secd upgrade >/dev/null
  say "upgrade aplicado e commitado (sec: upgrade schema); 'desfaz' reverte" \
      "upgrade applied and committed (sec: upgrade schema); 'undo' reverts it"
  warn_old_paths
}

update_gitignore() { # sec.db must be ignored before the upgrade commit (git add -A would take it)
  local changed
  changed=$(ensure_gitignore)
  [ "$changed" = 1 ] || return 0
  gitd add -- .gitignore
  gitd commit -q -m "chore: update sec install files" -- .gitignore
  say ".gitignore atualizado (sec.db fica fora do git)" ".gitignore updated (sec.db stays out of git)"
}

run_update() {
  [ -f "$DATA/sec.toml" ] && [ -e "$DATA/.git" ] ||
    die "nada para atualizar em $DATA: rode install.sh primeiro" "nothing to update in $DATA: run install.sh first"
  LANG_SEC=$(config_language)
  setup_code_repo
  SKIP_TESTS=1
  setup_venv
  ensure_data_guard
  setup_link
  update_gitignore
  update_schema
  setup_lock
  write_pointer
  say "Atualizado. Dados intactos; confira com: install.sh --check" \
      "Updated. Data untouched; verify with: install.sh --check"
}

# -------------------------------------------------------------------- check

ok() { printf 'ok    %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }

run_check() {
  local hooks h link
  ok "python $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  if [ -f "$DATA/sec.toml" ] && secd config check >/dev/null 2>&1; then
    ok "config"
    LANG_SEC=$(config_language)
  else
    fail "config: $DATA/sec.toml missing or invalid"
  fi
  if hooks=$(code_hooks_dir 2>/dev/null); then
    for h in pre-commit pre-push; do
      link=$hooks/$h
      if [ -L "$link" ] && [ -x "$link" ] && [ "$(cd "$(dirname "$link")" && cd "$(dirname "$(readlink "$link")")" && pwd -P)" = "$REPO/hooks" ]; then
        ok "code repo hook $h"
      else
        fail "code repo hook $h missing, not ours or not executable"
      fi
    done
  else
    fail "code repo is not a git repository"
  fi
  if [ -d "$DATA/.git" ]; then
    if [ -z "$(git -C "$DATA" remote)" ]; then ok "data repo has no remote"; else fail "data repo has a remote"; fi
    if [ -x "$DATA/.git/hooks/pre-push" ] && grep -qF "$DATA_PREPUSH_MARK" "$DATA/.git/hooks/pre-push"; then
      ok "data repo pre-push blocks pushes"
    else
      fail "data repo pre-push missing or not executable"
    fi
  else
    fail "data folder is not a git repository"
  fi
  case $REPO/ in
    "$DATA"/*)
      if [ -f "$DATA/.gitignore" ] && grep -qxF -- "$(relpath "$REPO" "$DATA")/" "$DATA/.gitignore"; then
        ok "code repo is git-ignored by the data repo"
      else
        fail "code repo is not in the data repo .gitignore"
      fi
      ;;
  esac
  local link_path=$DATA/.claude/skills/sec
  if [ -L "$link_path" ] && [ "$(cd "$link_path" 2>/dev/null && pwd -P)" = "$REPO/skill" ]; then
    ok "skill link"
  else
    fail "skill link missing or points elsewhere"
  fi
  local dbstatus
  dbstatus=$(secd db status 2>/dev/null | json_get status || true)
  case $dbstatus in
    clean|missing-db|sql-changed) ok "sec.db ($dbstatus)" ;;
    *) fail "sec.db and sec.sql: ${dbstatus:-unreadable}" ;;
  esac
  if [ -d "$DATA/.git" ] && git -C "$DATA" check-ignore -q sec.db; then
    ok "sec.db is git-ignored"
  else
    fail "sec.db is not git-ignored in the data repo"
  fi
  if [ -f "$DATA/sec.toml" ] && secd lock check >/dev/null 2>&1; then ok "lock"; else fail "lock missing or different from the template"; fi
  if [ "$DEMO" = 1 ]; then
    :
  elif [ -f "$HOME/.config/sec/path" ] && [ "$(cat "$HOME/.config/sec/path")" = "$DATA" ]; then
    ok "pointer file"
  else
    fail "pointer file ~/.config/sec/path missing or different"
  fi
  [ "$FAILS" = 0 ]
}

# --------------------------------------------------------------------- main

while [ $# -gt 0 ]; do
  case $1 in
    --data) [ $# -ge 2 ] || die "--data precisa de um valor" "--data needs a value"; DATA=$2; shift ;;
    --demo) DEMO=1 ;;
    --check) CHECK=1 ;;
    --update) UPDATE=1 ;;
    --yes) YES=1 ;;
    --adopt) ADOPT=yes ;;
    --no-adopt) ADOPT=no ;;
    --legacy-date|--legacy-origin)
      [ $# -ge 2 ] || die "$1 precisa de um valor" "$1 needs a value"
      LEGACY_ARGS+=("$1" "$2"); shift ;;
    --skip-venv) SKIP_VENV=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    --name|--slack-user|--dm-channel|--language|--timezone|--prefix|--doc-id|--partner)
      [ $# -ge 2 ] || die "$1 precisa de um valor" "$1 needs a value"
      case $1 in
        --name) NAME=$2 ;; --slack-user) SLACK_USER=$2 ;; --dm-channel) DM_CHANNEL=$2 ;;
        --language) LANGUAGE=$2 ;; --timezone) TIMEZONE=$2 ;; --prefix) PREFIX=$2 ;;
        --doc-id) DOC_ID=$2 ;; --partner) PARTNERS+=("$2") ;;
      esac
      shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "opção desconhecida: $1" "unknown option: $1" ;;
  esac
  shift
done
[ -z "$LANGUAGE" ] || LANG_SEC=$LANGUAGE

check_env
if [ "$DEMO" = 1 ] && [ -z "$DATA" ]; then DATA=${TMPDIR:-/tmp}/sec-demo; fi
resolve_data

if [ "$UPDATE" = 1 ] && { [ "$CHECK" = 1 ] || [ "$DEMO" = 1 ]; }; then
  die "--update não combina com --check nem --demo" "--update cannot be combined with --check or --demo"
fi
if [ "$UPDATE" = 1 ]; then
  run_update
  exit 0
fi
if [ "$CHECK" = 1 ]; then
  run_check && exit 0
  say "$FAILS verificação(ões) falharam." "$FAILS check(s) failed."
  exit 1
fi

if [ -e "$DATA/.git" ] && [ -n "$(git -C "$DATA" remote 2>/dev/null)" ]; then
  die "a pasta de dados tem um remote git; o sec nunca envia dados. Remova-o." \
      "the data folder has a git remote; sec never pushes data. Remove it."
fi
mkdir -p "$DATA"
DATA=$(cd "$DATA" && pwd -P)
PEND_EXISTED=0
ADOPTED=0
DEMO_SEEDED=0
setup_code_repo
setup_venv
setup_config
write_pointer
setup_data
adopt_existing
setup_link
setup_lock
run_selftest
say "Pronto. Abra o 'claude' em $DATA e use /sec." "Done. Open 'claude' in $DATA and use /sec."
