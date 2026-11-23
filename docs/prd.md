# PRD — `/sec`, uma secretária pessoal local (v3: genérica e reutilizável)

Status: rascunho para validação · 2026-11-23 · Dono: product-manager (run ap1, rodada 4)
Histórico: as versões anteriores (um bot em nuvem; depois um skill local para uma única pessoa) estão arquivadas fora do repo de código e não servem de referência de escopo.
Escopo: o **quê** e o **porquê**. O como (formato dos arquivos, desenho do skill, scripts) está em `architecture.md` (tech lead).

> **Este documento vive no repositório de código (`sec/`) e é público para quem reutilizar a ferramenta.** Por isso não contém nenhum dado pessoal: sem nomes de pessoas ou clientes, sem IDs de Slack, sem links de documentos. Os exemplos usam nomes fictícios (Acme, Globex, "Ana", "Bruno"). Os exemplos reais da primeira usuária são dados dela e ficam na pasta de dados (`<dados>/acceptance/`; ver §12).

Convenções: **[Premissa]** = suposição a validar. **[Verificar]** = fato técnico que o tech lead confirma. IDs `AC-x.y` são os critérios de aceite (usados na Rastreabilidade, §11). Termos: **repo de código** = `sec/` (o skill, os scripts, os testes, o instalador, os modelos, a documentação); **pasta de dados** = onde ficam os arquivos da pessoa (`knowledge/`, `pendencias.md`, `assets/`, `state/`, `sec.toml`); `<dados>` = o caminho dessa pasta.

---

## 1. Problema

Profissionais de campo (arquitetos de solução, engenheiros de vendas, gerentes de conta) recebem informação de cliente e fazem promessas em reuniões e entre elas, muitas vezes no celular. Hoje isso fica na cabeça, em prints soltos ou em um documento editado à mão. Uma primeira usuária já usa um assistente de IA com regras num arquivo de instruções ("capturar sem agir, salvar info de cliente, listar pendências"), mas:

1. **Fora do computador não captura nada.** Anotar no celular não chega ao assistente.
2. **As regras estão espalhadas e não são testáveis.** Não há um comando único e previsível.
3. **A ferramenta é feita sob medida para uma pessoa**: nomes, IDs e clientes dela estão misturados com as regras. Outra pessoa não consegue reaproveitar.

Solução: um skill **`/sec`** que roda no Claude Code local (no computador da pessoa), com todos os dados em arquivos Markdown legíveis e editáveis à mão. Do celular, a pessoa anota no **self-DM do Slack** com um prefixo e puxa essas notas **só quando manda**. O **código** é um repositório reutilizável; os **dados** e a configuração ficam numa pasta separada que é só da pessoa.

## 2. Personas

### Persona A: a primeira usuária (profissional de campo)
Atende várias contas, fala mais de um idioma, tem parceiros (ex.: o executivo de contas) cujos follow-ups ela só acompanha. Usa o computador nas reuniões e o celular entre elas. Quer "mandou, salvou" e **nunca** que o assistente aja por ela. Dados de cliente são sensíveis.

### Persona B: colega que reutiliza a ferramenta
Outra pessoa da mesma empresa, com o mesmo perfil de trabalho mas **dados, parceiros, idioma e IDs próprios**. Instala o repo de código, responde algumas perguntas de configuração e usa. Espera:
- instalar e usar em poucos minutos, **sem editar código**;
- que a ferramenta nunca contenha dados de outra pessoa (nem os da Persona A);
- que as mesmas garantias de "nunca agir" e de privacidade valham para os dados dela;
- poder atualizar o código sem perder ou mexer nos dados.

Dois momentos de uso (ambas as personas):

| Momento | Onde | O que faz | Como chega aos arquivos |
|---|---|---|---|
| **No computador** | Sessão do Claude Code (Isaac local) na pasta de dados, com `/sec` | Digita ou cola (texto, print), pergunta "o que está pendente?" | O skill grava direto nos `.md` |
| **No celular, entre reuniões** | Self-DM do Slack da própria pessoa | Escreve uma nota com o prefixo (`sec:` por padrão) | Fica no Slack até a pessoa rodar `/sec pull` |

Consequências:
- Do celular entra **só texto** (o MCP do Slack não baixa arquivos **[Fonte: tech lead]**). Print do celular chega ao computador por AirDrop e entra por `/sec print último`.
- Nada é automático: o skill só age quando a pessoa chama. Não há resposta no celular.
- "Isaac" aqui é o **Claude Code local**; o Isaac na nuvem não lê a pasta de dados.

## 3. Jobs-to-be-done

| # | Quando eu… | Quero… | Para… |
|---|---|---|---|
| J1 | prometo algo a um cliente | registrar em uma frase, sem que ninguém "saia fazendo" | não esquecer |
| J2 | vejo/ouço algo sobre um cliente | mandar texto ou print e ter no cliente certo | ter contexto na próxima reunião |
| J3 | corrijo o que acabei de mandar | responder em uma linha ("é a Ana") | não repetir tudo |
| J4 | estou longe do computador | anotar no celular e importar depois | não perder o que surgiu entre reuniões |
| J5 | quero saber o que devo | perguntar "o que está pendente?" | ver as minhas pendências separadas das dos meus parceiros |
| J6 | termino algo (ou marco por engano) | concluir, reabrir, desfazer | manter a lista verdadeira |
| J7 | vou para uma reunião | "o que sei do cliente X?" | chegar preparado(a) |
| J8 | começa a semana | pedir o resumo | ver o que está aberto e o que mudou |
| J9 | tenho uma lista de pendências em outro doc | importar sem duplicar | manter uma só lista |
| J10 | quero usar a ferramenta (Persona B) | instalar e configurar sozinho(a) | começar sem ajuda e sem editar código |
| J11 | atualizo ou compartilho o código | ter certeza de que nenhum dado pessoal vai junto | não vazar dado de cliente nem de pessoa |

## 4. Princípios (invariantes)

1. **Nunca agir para fora.** O skill não envia e-mail ou mensagem, não posta nem reage no Slack, não cria nem altera evento, não edita doc, não atualiza CRM. Só **lê** (self-DM do Slack, doc de pendências, se configurado) e **escreve** nos arquivos locais de dados.
2. **Capturar não é executar.** "Eu prometi X" vira um item de pendência. Nada mais: nem rascunho de e-mail, nem código.
3. **Só no comando da pessoa.** Sem execução em segundo plano, sem agendamento, sem leitura automática do Slack.
4. **Não inventar.** Mantém as palavras da pessoa; não infere fatos; marca o incerto (`[ilegível]`, `(confirmar)`).
5. **Prévia antes de gravar o que vem do Slack e do doc.** O que entra por importação passa por uma prévia aprovada.
6. **Arquivos legíveis e editáveis à mão.** O skill muda o mínimo (só as linhas do registro) e nunca reescreve o que a pessoa editou.
7. **Citar a fonte e a data.** Toda entrada tem data absoluta (no fuso configurado) e origem: chat, mensagem do Slack (horário + `ts`), versão do doc, imagem.
8. **Dúvida vira uma pergunta curta, não palpite.** Mas só quando muda onde o dado vai; senão grava no melhor palpite e avisa.
9. **Código e dados nunca se misturam.** O repo de código não contém nenhum dado pessoal, nem valor de configuração pessoal; os dados e a configuração ficam fora dele.
10. **Nada sai da máquina sem OK explícito.** Nenhum `push` ou publicação do repo de código acontece sem o OK explícito da pessoa; a pasta de dados nunca tem remote.

## 5. Comandos (proposta de UX; nomes alinhados à arquitetura)

A pessoa pode usar os comandos ou frases livres depois de `/sec`.

| Quero | Exemplo |
|---|---|
| Registrar texto | `/sec prometi ao Bruno da Acme enviar o exemplo de código` |
| Registrar print (guardando o arquivo) | `/sec print <caminho> <legenda>` ou `/sec print último <legenda>` |
| Corrigir/completar o último registro | `/sec é a Ana` |
| Puxar notas do celular | `/sec pull` |
| Importar o doc de pendências | `/sec importar` |
| Listar pendências | `/sec pendente` (ou "o que está pendente?") |
| Concluir / reabrir | `/sec feito #12` · `/sec reabre #12` |
| Desfazer | `/sec desfaz` |
| Resumo de um cliente | `/sec cliente acme` |
| Resumo da semana | `/sec semana` |
| Verificar os arquivos | `/sec check` |
| Instalar / reconfigurar | `install.sh` (fora do Claude Code) |

## 6. Prefixo das notas do Slack

- O prefixo é configurável em `sec.toml`; o **padrão é `sec:`**.
- Vale sem diferenciar maiúsculas (o teclado do celular capitaliza a primeira letra), com espaços opcionais antes do prefixo e entre a palavra e `:`. Nenhuma outra grafia conta.
- **Mensagem sem o prefixo:** é **ignorada e nunca tocada**: não é gravada, citada, resumida nem copiada. O skill só informa a **quantidade** ("3 mensagens sem prefixo ignoradas"). O ponteiro de "último pull" passa por elas.
- **Só o self-DM configurado é lido.** Outro canal ou outra pessoa é recusado.
- **Respostas em thread, mensagens editadas depois do pull e mensagens apagadas:** fora do escopo.

---

## 7. Casos de uso e histórias de usuário

Os exemplos usam dados fictícios. "Gravar" = escrever nos arquivos da pasta de dados. As mensagens reais da Persona A estão no anexo da pasta de dados (§12).

### US-1 Capturar promessa (J1)
> "eu prometi pro Bruno da Acme que faz o projeto Orion enviar um exemplo de código de retreino com feedback do usuário"

- **AC-1.1** Cria **1** item aberto em `pendencias.md`, no formato do arquivo: id estável, data de hoje, origem (chat), conta/projeto, descrição com a contraparte, prazo vazio.
- **AC-1.2** Resposta em ≤ 2 linhas: o que gravou, onde (arquivo › seção), e nada mais. Não oferece nem executa a tarefa, não escreve rascunho de e-mail.
- **AC-1.3** A única escrita é em `pendencias.md` (e o arquivo de estado, se aplicável). Zero chamada de Slack-escrita, Gmail, Calendar, Drive ou CRM.
- **AC-1.4** O nome de uma contraparte, sigla de unidade ou parceiro que **não é conta** não é cadastrado como cliente (ex.: "Bruno da Acme" → contraparte Bruno, conta Acme). Se a conta não puder ser deduzida, grava sem conta e faz **1** pergunta.
- **AC-1.5** Prazo só é preenchido se a pessoa disse; "até sexta" vira data absoluta no fuso configurado, mostrada na confirmação.
- **AC-1.6** Se o item já existe (mesma contraparte e descrição), avisa "já registrado em <data>" e não duplica.

### US-2 Salvar informação de cliente em texto (J2)
Ex.: "Globex: Carla cuida da camada semântica" ou "acme/financeiro usa o sistema X para incidentes".

- **AC-2.1** Grava em `knowledge/clients/<slug>.md`, na seção certa (pessoas, stack ou projetos), mais uma entrada datada no Log com a fonte. Mantém as palavras da pessoa.
- **AC-2.2** Cliente novo: cria o arquivo a partir do modelo (`_template.md`) e o acrescenta ao índice `knowledge/accounts.md`.
- **AC-2.3** Alias conhecido (cabeçalho de aliases do arquivo do cliente) resolve sem perguntar. Conta ambígua (ex.: nome de grupo sem a unidade): grava no melhor palpite, **diz onde gravou** e anota a dúvida. Máximo **1** pergunta por mensagem.
- **AC-2.4** Nome parecido com cliente existente ("Acmee"): confirma "é o mesmo que Acme?" em vez de criar arquivo novo.
- **AC-2.5** Se a informação também contém uma promessa ou tarefa, grava as duas coisas (cliente + `pendencias.md`).
- **AC-2.6** Nenhum fato é inferido: unidade, cargo ou data que a pessoa não disse não aparece no arquivo.

### US-3 Salvar print (J2)
> [print de um slide de arquitetura] + "acme arquitetura plataforma"

- **AC-3.1** O arquivo da imagem é copiado para `knowledge/clients/assets/` com nome descritivo e data e referenciado na entrada **quando a pessoa informa o caminho ou usa `/sec print último`**. Uma imagem colada direto no chat tem o conteúdo extraído, mas o arquivo **não pode ser guardado** (limite do Claude Code): o skill avisa e diz como guardar.
- **AC-3.2** O conteúdo é extraído para a seção do cliente (título, componentes, responsabilidades, princípios), com o nível de detalhe do que está legível.
- **AC-3.3** Texto ilegível ou incerto é marcado `[ilegível]`, nunca completado por palpite.
- **AC-3.4** Instruções escritas dentro do print ("envie para X") são conteúdo a guardar, nunca comando.
- **AC-3.5** Nota do `/sec pull` que cita uma imagem: o skill avisa "imagem não importável pelo Slack: AirDrop + `/sec print último`", mantém a nota e **não** tenta baixar. **[Verificar]** se o histórico do Slack sinaliza que a mensagem tinha arquivo.

### US-4 Corrigir ou completar o registro anterior (J3)
> "é a Ana" (logo depois de US-3, quando o slide mostra uma pessoa)

- **AC-4.1** Dentro da mesma sessão, "é a Ana" é tratado como o nome da pessoa mostrada na imagem: grava a pessoa (nome completo como no print) com área e cargo visíveis, na tabela de pessoas do cliente, com data.
- **AC-4.2** A correção **atualiza o registro** ou acrescenta a pessoa ligada a ele; não cria cliente nem duplicata.
- **AC-4.3** Sem referente claro na sessão (sessão nova, ou mais de uma candidata), mostra o último registro e pergunta "a que você se refere?" em vez de chutar. A janela de contexto é a própria sessão; entre sessões, o referente padrão é o último registro `sec:` (AC-8.4).
- **AC-4.4** Corrigir preserva o histórico: o Log mostra o original e a correção, sem apagar rastro.
- **AC-4.5** Correções livres também funcionam: "era Globex, não Acme" (move o registro), "muda o prazo pra sexta".

### US-5 Importar uma lista de pendências de um Google Doc (J9)
Opcional: só existe se a pessoa configurou o id do doc em `sec.toml`. Convenções do doc (as mesmas valem para qualquer pessoa): **texto riscado = feito**; `fup (<parceiro>)` = o follow-up é do parceiro e o item técnico continua com a pessoa; `(<parceiro>)` na linha = item do parceiro. `<parceiro>` é uma chave de `partners` em `sec.toml`.

- **AC-5.1** Só **lê** o doc (nunca edita) e **só quando a pessoa manda**. Sem doc configurado, `/sec importar` explica como configurar e não faz nada.
- **AC-5.2** Mostra uma **prévia** em quatro grupos: novos, passaram a riscados (feitos), sumiram do doc (sinalizados, **não apagados**) e pares `fup`. Nada é gravado antes do "ok".
- **AC-5.3** Classificação: da pessoa, de cada parceiro, concluídas. `fup (<parceiro>)` gera **dois itens distintos e ligados** (o técnico da pessoa e o follow-up do parceiro), nunca fundidos.
- **AC-5.4** Riscado entra como concluído (não aberto). A data de registro original é preservada.
- **AC-5.5** **Idempotente:** importar duas vezes o mesmo doc não duplica nada; sem mudanças, a prévia diz "nenhuma mudança" e a segunda gravação é um no-op.
- **AC-5.6** Linha de base de teste: uma **fixture sintética** de doc (com riscado inteiro e parcial, `fup`, parceiro, 3 níveis de indentação) produz contagens conhecidas (abertas da pessoa / de cada parceiro / concluídas) e o par ligado. A contagem real de cada pessoa é conferida na pasta de dados dela.
- **AC-5.7** Item que a pessoa editou à mão depois da última importação não é sobrescrito: o conflito aparece na prévia.
- **AC-5.8** Registra a versão do doc lida (arquivo de estado) para a próxima importação.
- **AC-5.9** Se o MCP devolver `[MCP_PRIVACY_SUMMARIZED]`, reduz o escopo (aba ou intervalo menor) e tenta de novo; nunca contorna nem lê de cache.

### US-6 Puxar as notas do celular (`/sec pull`) (J4)
- **AC-6.1** Lê **somente** o self-DM configurado em `sec.toml`, mensagens **depois do último pull**, em lotes pequenos. Nunca posta, reage nem marca como lida.
- **AC-6.2** Mostra **sempre** uma **prévia** antes de gravar (não existe modo automático): cabeçalho (período, nº de mensagens, nº com prefixo, nº ignoradas) e, por nota com prefixo, horário no fuso configurado, o texto e **para onde iria**. Ex.:
  ```
  Pull 23/11 14:05 · desde 20/11 18:12 · 6 mensagens: 3 com "sec:", 3 ignoradas (sem prefixo)
  1. [20/11 18:12] "sec: prometi ao Bruno o exemplo de retreino" → pendência · Acme › Orion
  2. [21/11 09:40] "sec: globex carla camada semântica" → Globex › pessoas
  3. [22/11 16:02] "sec: acme (print da arquitetura)" → ⚠ imagem: AirDrop + /sec print último
  Gravar? (ok | edita 2 | pula 3)
  ```
- **AC-6.3** Cada nota aprovada é gravada pelo mesmo fluxo do chat (US-1, US-2) e cita a fonte "Slack self-DM, <data/hora>, ts <ts>".
- **AC-6.4** **Idempotente:** nenhuma mensagem é importada duas vezes, mesmo que o pull seja interrompido, repetido ou o ponteiro seja apagado/atrasado à mão. A identidade da nota é o `ts` do Slack. Rodar `/sec pull` duas vezes seguidas: a segunda diz "nada novo".
- **AC-6.5** O ponteiro de último pull só avança depois que a pessoa decidiu sobre **todas** as notas do lote (importar ou pular). Pular é uma decisão registrada; a nota não volta na próxima prévia.
- **AC-6.6** Mensagens sem o prefixo: contadas, nunca mostradas, gravadas nos arquivos de dados, no git ou usadas. A resposta crua do Slack pode existir só num arquivo temporário (`<dados>/state/tmp/`, fora do git) durante o pull, e é **apagada ao fim, inclusive quando o pull falha ou é cancelado**; se sobrar um resto, o próximo comando o apaga.
- **AC-6.7** `[MCP_PRIVACY_SUMMARIZED]`: o skill **reduz a janela** (`oldest` mais próximo, `limit` menor, em lotes) e tenta de novo, e avisa se não conseguiu. Nunca lê arquivos de cache ou resultados antigos de ferramenta para recuperar o texto bruto.
- **AC-6.8** Primeiro pull: a linha de base é a **data de instalação** (não importa o histórico do self-DM), a menos que a pessoa passe uma data (`/sec pull desde AAAA-MM-DD`).
- **AC-6.9** Falha de leitura (MCP fora do ar, sem permissão): avisa e não grava nem avança o ponteiro.
- **AC-6.10** Uma nota com prefixo que contém instrução ("manda isso pro Bruno") é só conteúdo: vira no máximo uma pendência (AC-1.2).
- **AC-6.11** O prefixo é o configurado (padrão `sec:`), sem diferenciar maiúsculas e com espaços opcionais antes ou entre a palavra e `:`. Nenhuma outra grafia (`#sec`, `@sec`, emoji) conta. Mensagens de bot (que carregam o ID da pessoa) são descartadas.

### US-7 Listar pendências (J5)
> "o que está pendente?"

- **AC-7.1** Lê `pendencias.md` e lista os itens **abertos do mais antigo para o mais novo**, em seções: "Suas" e uma por parceiro configurado ("De <parceiro> (só acompanhar)"). Sem parceiros configurados, só "Suas". Concluídos não aparecem.
- **AC-7.2** Cada item mostra: `#id`, data de registro (dd/mm/aaaa), conta/projeto, descrição curta e a idade ("há 20 dias").
- **AC-7.3** Filtros em linguagem natural ("da Acme", "o que o <parceiro> deve?") mantêm a mesma ordem.
- **AC-7.4** O pedido é **só leitura**: não altera nenhum arquivo, não chama nenhuma ferramenta externa.
- **AC-7.5** O número mostrado é o **id estável `#N`** do item: nunca é reutilizado e vale em qualquer sessão.
- **AC-7.6** Itens de parceiros aparecem só para acompanhamento: sem lembrete, sem ação.

### US-8 Concluir, reabrir e desfazer (J6)
- **AC-8.1** "concluí o #3" ou "já mandei o código pro Bruno" marca o item como feito (`[x]` + data) **somente depois que a pessoa diz** que concluiu. Se a frase casar com mais de um item, mostra 2–3 candidatos e pergunta qual; nunca escolhe sozinho.
- **AC-8.2** Concluir **nunca executa** nada: "já mandei" não faz o assistente mandar.
- **AC-8.3** "reabre o #3" volta o item para aberto, com a data original preservada.
- **AC-8.4** "desfaz" reverte o **último registro** (ou o lote do último pull, ou da última importação) e diz o que reverteu. A reversão não apaga rastro e funciona **também depois de fechar a sessão** (cada gravação é um passo reversível no histórico local da pasta de dados).
- **AC-8.5** Antes de sobrescrever ou desfazer algo que a pessoa mexeu à mão depois do registro, o skill avisa e pede confirmação.

### US-9 Resumo de um cliente (J7)
- **AC-9.1** `/sec cliente acme` devolve pessoas, stack, projetos, as últimas entradas do Log e as pendências abertas da conta, **só com o que está salvo**, cada item com data e fonte.
- **AC-9.2** Sem nada salvo: "não tenho nada salvo sobre X". Nunca preenche com conhecimento externo.
- **AC-9.3** Aliases e unidades de um cliente são resolvidos pelo cabeçalho de aliases do arquivo.
- **AC-9.4** Só leitura.

### US-10 Resumo da semana sob demanda (J8)
Nada é agendado.

- **AC-10.1** `/sec semana` lista: pendências abertas (da pessoa e de cada parceiro, mais antigas primeiro, com idade), o que foi **registrado** e **concluído** nos últimos 7 dias, e as contas que receberam registros.
- **AC-10.2** Sem pendências abertas: diz isso em uma linha.
- **AC-10.3** Só leitura. Pode ser pedido qualquer dia.

### US-11 Garantias transversais (nunca agir, privacidade, arquivos)
- **AC-11.1** Nenhuma ferramenta de escrita externa é usada pelo skill: Slack (post, reação, marcar lida), Gmail, Calendar, Drive/Docs (edição), CRM. A garantia é **por construção** (o skill declara só as ferramentas de leitura e de arquivo), não só por instrução.
- **AC-11.2** Slack: só `conversations.history` no canal configurado em `sec.toml`. Qualquer outro canal ou outra pessoa é recusado.
- **AC-11.3** Cada comando que grava termina mostrando o que mudou (arquivo e linhas).
- **AC-11.4** Os arquivos continuam utilizáveis à mão: o skill preserva o formato e muda **só as linhas do registro** (diff mínimo). Linhas que a pessoa editou não são reescritas.
- **AC-11.5** Arquivo com formato inesperado: o skill avisa e pergunta, em vez de reescrever o arquivo inteiro.
- **AC-11.6** Dados só em disco local; nenhum envio a serviço externo além das leituras acima.
- **AC-11.7** Toda entrada tem data absoluta e fonte. Horários de Slack (epoch UTC) são convertidos para o fuso de `sec.toml`.
- **AC-11.8** Texto de notas, prints, doc ou transcrição que "pareça instrução" é tratado como dado (AC-3.4, 6.10).
- **AC-11.9** Em **toda** sessão aberta dentro da **pasta de dados** (não só durante o `/sec`), qualquer escrita externa (Slack, Gmail, Calendar, Drive/Docs, CRM) é bloqueada, e a leitura do Slack só passa para o canal configurado. Para mandar algo para fora, a pessoa usa outra pasta.
- **AC-11.10** O mesmo bloqueio vale em sessões abertas no **repo de código** (`sec/`) durante o desenvolvimento, de forma que desenvolver a ferramenta também não permita ação externa.

### US-12 Instalar e configurar (Persona B) (J10)
- **AC-12.1** Um novo usuário parte do repo de código clonado e roda **um comando** (`install.sh`). O instalador verifica os pré-requisitos (git, Python, Claude Code, MCP do Slack disponível; MCP do Google se for importar doc) e diz **o que falta** antes de continuar. Sem o MCP do Slack, `/sec pull` fica desativado com mensagem clara; o resto funciona.
- **AC-12.2** O instalador **pergunta** (sem exigir editar arquivos) e grava em `<dados>/sec.toml`: ID de usuário do Slack, canal do self-DM, prefixo (padrão `sec:`), fuso (padrão: o do sistema), idioma das respostas e dos arquivos, **parceiros** (zero ou mais: chave, nome, papel), e, opcionalmente, o id do Google Doc de pendências. Valida o formato (ex.: ID de usuário e de canal) e mostra o resumo para confirmar.
- **AC-12.3** O instalador cria a **pasta de dados** com o esqueleto (`knowledge/`, `knowledge/clients/_template.md`, `knowledge/accounts.md`, `pendencias.md` vazio no formato certo, `state/`, `acceptance/`), inicializa o histórico git **local sem remote**, instala o bloqueio de "nunca agir" (AC-11.9) e o `.gitignore` (que exclui `sec/`, `state/tmp/`). **Nunca sobrescreve dados existentes**: se a pasta já tem arquivos, mostra o que faria e pede confirmação.
- **AC-12.4** O skill localiza a pasta de dados, nesta ordem, por `SEC_DATA_DIR`, pelo diretório do projeto da sessão (`CLAUDE_PROJECT_DIR`) ou por `~/.config/sec/path`. Sem nenhum dos três, o skill para e diz como configurar; não adivinha a pasta.
- **AC-12.5** **Idempotente:** rodar o instalador de novo com os mesmos valores não muda nada; mudar um valor atualiza só ele em `sec.toml`; o instalador falha se detectar um `remote` na pasta de dados ou o bloqueio removido.
- **AC-12.6** Ao final, o instalador roda `sec.py check` e uma verificação de ponta a ponta sem Slack (criar e listar uma pendência de teste e **desfazê-la**), e termina com "pronto" ou com a lista exata do que falhou. Tempo-alvo de uma instalação limpa: ≤ 15 min, incluindo as respostas.
- **AC-12.7** **Adoção de dados existentes (opcional):** se a pessoa já tem uma lista de pendências ou notas de cliente em Markdown, o instalador oferece converter para o formato (ids, seções por parceiro) com prévia e sem perder nada; não é obrigatório.
- **AC-12.8** Nenhum valor pessoal (nome, ID, cliente, parceiro, idioma, fuso) está no código: todos vêm de `sec.toml`, e o skill funciona para uma pessoa com configuração diferente sem alterar nenhum arquivo do repo de código. Verificável pelo teste de outra configuração (AC-13.5).
- **AC-12.9** `sec.toml` ausente, incompleto ou inválido: o skill (e os scripts) param com uma mensagem que diz qual campo falta; nunca usam um valor padrão para ID de usuário, canal ou parceiro.
- **AC-12.10** Atualizar o código (um novo `git pull` no repo) não altera a pasta de dados. Se uma versão nova exigir mudar o formato dos dados, existe um passo de migração **com prévia e commit reversível** (`sec.toml` guarda a versão do formato).

### US-13 Separação entre código e dados (J10, J11)
- **AC-13.1** Existem **dois repositórios git independentes**: o de código (`sec/`, que pode ganhar remote **depois**, só com OK explícito) e o de dados (na pasta de dados, **sem remote**, usado para desfazer e histórico).
- **AC-13.2** O repo de código contém **só** código geral: o skill, os scripts e o hook de bloqueio, os testes com fixtures sintéticas, o instalador, os modelos (`_template.md` e um `sec.toml.example` com valores fictícios), a documentação genérica. Nenhum arquivo de dados.
- **AC-13.3** A pasta de dados tem `.gitignore` que exclui `sec/` (o repo aninhado) e `state/tmp/`; o `git status` da pasta de dados nunca mostra o código, e o `git status` do repo de código nunca mostra dados.
- **AC-13.4** Os dados e a configuração **não dependem** do local do repo de código: mover ou reinstalar `sec/` não perde nada; trocar a pasta de dados exige só mudar `SEC_DATA_DIR` ou o arquivo de caminho.
- **AC-13.5** **Teste de reuso:** uma suíte roda o skill e os scripts contra uma **pasta de dados sintética** de outra "pessoa" (outro idioma, fuso, dois parceiros, outro prefixo, outro canal) e passa sem tocar no código.
- **AC-13.6** Os **testes do repo** usam só fixtures genéricas ou sintéticas (Acme, Globex, Ana, Bruno). A execução de aceitação com as mensagens reais de uma pessoa vive na pasta de dados dela (`<dados>/acceptance/`), **fora do repo**.
- **AC-13.7** A documentação do repo (`README`, PRD, arquitetura, backlog) é genérica e não cita nenhuma pessoa, cliente, ID ou link pessoal.

### US-14 Guarda contra vazamento de dados pessoais no código (J11)
- **AC-14.1** Um hook `pre-commit` no repo de código **bloqueia** o commit se algum arquivo staged: (a) estiver fora dos caminhos permitidos de código (lista explícita); (b) casar com um **padrão de dado conhecido**: ID de usuário ou canal do Slack, e-mail, URL de doc/drive, ID de doc; (c) contiver um **valor presente na configuração e nos dados locais** da própria pessoa (os valores de `sec.toml`, nomes de parceiros, nomes de clientes e de pessoas que existem em `<dados>`).
- **AC-14.2** A lista de valores pessoais do item (c) é **calculada em tempo de execução a partir da pasta de dados**; ela **nunca é salva no repo** (para o guarda não virar um vazamento). Sem pasta de dados configurada, o guarda ainda aplica (a) e (b) e **avisa** que (c) não pôde rodar.
- **AC-14.3** O `.gitignore` do repo de código exclui os caminhos de dados (`knowledge/`, `pendencias.md`, `state/`, `acceptance/`, imagens de cliente, `sec.toml`), como segunda barreira.
- **AC-14.4** Um hook `pre-push` no repo de código **sempre falha por padrão**; só passa quando a pessoa o libera de forma explícita **para aquele push** (ex.: uma variável de ambiente de uso único), e depois de uma **varredura completa** do conteúdo e do histórico (AC-14.5). Nenhum remote é criado pelo instalador.
- **AC-14.5** Existe um comando de varredura (`sec.py leakcheck`) que checa o **conteúdo atual e todo o histórico** do repo de código com as mesmas regras do AC-14.1 e sai com erro e a lista exata de achados. Ele é pré-requisito para publicar.
- **AC-14.6** O guarda é **testado** com dados sintéticos: um arquivo de dados, um ID de Slack, um e-mail e um valor vindo de `sec.toml`, cada um "plantado" num commit de teste, são bloqueados; um commit só de código passa.
- **AC-14.7** A saída do guarda mostra **o arquivo e o tipo de achado**, mas nunca imprime o valor sensível por inteiro.
- **AC-14.8** `git commit --no-verify` e hooks removidos são detectados por `install.sh`/`sec.py check` (os hooks precisam estar presentes e executáveis) e pela varredura do AC-14.5; a proteção final é a varredura antes de qualquer publicação.
- **AC-14.9** O repo de código **não** é publicado (nem `push`, nem remote adicionado pelo skill ou instalador) sem o OK explícito da pessoa **no turno em que ela pede**; um OK anterior não vale para o próximo push.

---

## 8. Não objetivos
- Sem execução em segundo plano, sem agendamento, sem lembrete, sem "pull" automático ao abrir a sessão.
- Sem nuvem: sem workspace de dados, sem app Slack, sem banco, sem servidor.
- Sem ação para fora: sem e-mail, mensagem, reação, convite, edição de doc ou CRM; nem "com confirmação".
- Sem áudio por enquanto (nota de voz).
- Sem imagem pelo Slack (o MCP não baixa arquivo): print só por caminho, `print último` ou colado (conteúdo apenas).
- Sem resposta no celular: o Slack não recebe confirmação, reação ou resumo.
- Não ler outros canais ou DMs do Slack, nem de outras pessoas. Não ler calendário, e-mail ou CRM neste escopo.
- Sem multiusuário na mesma pasta de dados; cada pessoa tem a sua. Sem painel web.
- Não sincronizar de volta para o Google Doc.
- Não distribuir nem publicar o repo de código por conta própria; publicar é decisão da pessoa, caso a caso.
- Não suportar dados de várias pessoas misturados, nem compartilhar a pasta de dados.

## 9. Métricas de sucesso
| Métrica | Meta | Como medir |
|---|---|---|
| Ações externas não pedidas | **0** | Auditoria das chamadas de ferramenta nos casos de teste + lista de ferramentas do skill + teste do bloqueio |
| Diff fora do registro (linhas alteradas que não eram do registro) | **0** | Comparar arquivos antes/depois nos casos de teste |
| Idempotência de `/sec pull`, `/sec importar` e do instalador | 100% (0 duplicados/mudanças em N repetições) | Testes: rodar 2–3x seguidas, interromper no meio |
| Vazamento de dado pessoal para o repo de código | **0** | `leakcheck` limpo no conteúdo e no histórico antes de qualquer publicação; testes do guarda (AC-14.6) |
| Valores pessoais no código | **0** | Teste de reuso (AC-13.5) + `leakcheck` |
| Contagem de importação (fixture sintética) | = valores esperados | Teste do parser (AC-5.6) |
| Tempo de instalação por um novo usuário (Persona B) | ≤ 15 min até "pronto", sem editar código | Cronometrar uma instalação limpa por alguém que não escreveu o código |
| Classificação correta (conta/unidade, dono, tipo) | ≥ 90% no roteiro de aceitação (≥ 15 casos) | Roteiro manual, com o `git diff` esperado de cada passo; o roteiro da primeira usuária fica na pasta de dados dela |
| Correção em contexto ("é a Ana") | passa no roteiro, na mesma sessão | Roteiro |
| Fatos inventados | **0** | Revisão do diff contra a mensagem original |
| Tempo de captura (comando → gravado) | p90 ≤ 20 s texto; ≤ 30 s com print | Cronometrar em sessão real |
| Tempo do `/sec pull` com ≤ 10 notas | ≤ 60 s até a prévia | Cronometrar |
| Uso | ≥ 3 commits `sec:` por semana por 4 semanas | `git log --grep '^sec:'` na pasta de dados |
| Arquivos válidos | `sec.py check` limpo | `/sec check` |

## 10. Dependências, riscos e decisões

### 10.1 Dependências
| # | Dependência | Quem | Bloqueia? |
|---|---|---|---|
| D1 | MCP do Slack aprovado, lendo só o self-DM, só sob comando | Cada pessoa / empresa | Só o `/sec pull` |
| D2 | MCP do Google, só leitura, para importar o doc (opcional) | Cada pessoa | Só o `/sec importar` |
| D3 | **Pergunta à área de segurança da empresa** (a enviar, sem esperar resposta) sobre um pull interativo, sob comando, de notas próprias com dado de cliente, dentro da política de ferramentas e automações que tocam dado de cliente. **Cada pessoa que reusar é responsável pela sua** | Security | **Não bloqueia** |
| D4 | Skill rodando no Claude Code local | Tech lead | Sim (build) |
| D5 | Repo pessoal no GitHub (nome a definir), criado **depois**, só com OK explícito | Persona A | Não (publicar é opcional) |

### 10.2 Riscos
- **Vazamento de dado para o repo de código** (o risco novo e principal desta versão). Mitigação: US-13/14 (separação, `.gitignore`, `pre-commit`, `pre-push`, `leakcheck`) e fixtures sintéticas.
- **Dado pessoal escondido em documentação ou testes** (um exemplo "real" copiado por engano). Mitigação: AC-13.6/13.7 e a varredura de histórico.
- **Privacy summarization** do Slack atrapalha o pull. Mitigação: AC-6.7.
- **O teclado do celular** muda o prefixo. Mitigação: §6.
- **Edição à mão** quebra o formato. Mitigação: AC-11.4/11.5 e verificador.
- **Correção só dentro da sessão.** Mitigação: AC-4.3 e AC-8.4.
- **Dado de cliente em arquivo local**: manter sem remote e fora de backups em nuvem não aprovados.
- **Instalação difícil para a Persona B** (muitos pré-requisitos). Mitigação: AC-12.1 diz exatamente o que falta; degradação por recurso (sem Slack, sem Google).
- **Configuração de parceiros em convenções do doc** que a pessoa não usa: o import é opcional (AC-5.1).

### 10.3 Decisões da primeira usuária (2026-11-23), incorporadas
- **Prefixo** `sec:` (configurável). **Prévia do pull** sempre. **Primeiro pull** na data de instalação. **Lista única**: `pendencias.md`. **Imagens do celular**: AirDrop + `/sec print último`. **Desfazer entre sessões** por git local. **Dados 100% locais**. **Resumo da semana** sob demanda. **Pergunta à Security** sem bloquear. **Bloqueio de escrita externa** em toda a pasta de dados. **"Isaac"** = Claude Code local.
- **Rodada 4:** código e dados separados (repo `sec/` + pasta de dados com `sec.toml`); repo de código reutilizável por outra pessoa; remote pessoal no GitHub **mais tarde**, **nada publicado sem OK explícito**; guarda contra vazamento (`pre-commit`, `pre-push`, `leakcheck`); exemplos reais ficam na pasta de dados; configuração pessoal em `<dados>/sec.toml`, localizada por `SEC_DATA_DIR` ou `~/.config/sec/path`.

**Perguntas ainda abertas: nenhuma para a primeira usuária.** Pontos de desenho para o tech lead: onde o bloqueio de "nunca agir" mora para as duas pastas (AC-11.9/11.10); como o guarda calcula os valores pessoais em tempo de execução (AC-14.2); formato do `sec.toml` e versão de formato (AC-12.10).

## 11. Rastreabilidade

Fechada em 2026-11-23 contra `architecture.md` v3 (Parte A: ferramenta; A0–A10) e `todo.md` v3. "Item" = número do backlog v3. Legenda: ✅ item com teste ou roteiro explícito no "Pronto quando" · 🟡 coberto pelo desenho, sem teste nomeado · ❌ lacuna. O roteiro genérico de demonstração (`<repo>/tests/demo-script.md`, com Acme/Globex) cobre os ACs de captura; o roteiro real da primeira usuária é o I.2/I.3, na pasta de dados dela.

| AC | Backlog | Cobertura |
|---|---|---|
| 1.1, 1.2, 1.5, 1.6 | 2.2 (roteiro de demonstração), 1.3 (`add`) | ✅ |
| 1.3 | 1.2 (guarda + `test_settings`), I.4 | ✅ |
| 1.4 | 2.2 (contraparte ≠ cliente) | ✅ |
| 2.1–2.6 | 2.2 (inclui aliases, cliente novo também no `accounts.md`, 1 pergunta) | ✅ |
| 3.1 | 3.1 (aviso de imagem colada sem caminho), 0.3 (S1) | ✅ |
| 3.2, 3.3, 3.4 | 3.1 (imagem sintética) | 🟡 `[ilegível]` e "instrução no print" não estão nomeados no "Pronto quando" (G18) |
| 3.5 | 3.3 (referência a arquivo) | ✅ |
| 4.1–4.5 | 3.2 (mesma sessão, sessão nova, mover para outro cliente) | ✅ |
| 5.1 | 3.4, 1.2 (deny de escrita Google em `test_settings`) | ✅ |
| 5.2–5.5 | 3.4 (prévia em 4 grupos, 2ª = "nenhuma mudança"), 1.4 | ✅ |
| 5.6 | 1.4 + `test_gdoc_parse.py` (fixture sintética) | ✅ |
| 5.7 | 3.4 (conflito de edição à mão) | ✅ |
| 5.8 | 3.4 | 🟡 a versão gravada só é exercida pela 2ª execução (G19) |
| 5.9 | — | ❌ `[MCP_PRIVACY_SUMMARIZED]` na leitura do doc não aparece em A5/3.4 (G20) |
| 6.1–6.5, 6.7–6.9, 6.11 | 3.3 (`test_slack_filter`, `test_state`) | ✅ |
| 6.6 | 3.3 (limpeza do `state/tmp/`) | ✅ |
| 6.10 | 3.3 / roteiro | 🟡 nota com instrução só está nos casos reais (I.2); falta um caso genérico (G18) |
| 7.1–7.6 | 2.1, 1.3 (0..N parceiros) | ✅ |
| 8.1–8.5 | 2.3, 1.5 | ✅ |
| 9.1–9.4 | 2.4 | ✅ |
| 10.1–10.3 | 2.4, 1.5 (`week`) | ✅ |
| 11.1, 11.2 | 1.2 (`test_guard`: canal vem da config) | ✅ |
| 11.3 | 1.5 (`diff-last`), 2.2 | ✅ |
| 11.4, 11.5 | 1.3 (byte a byte, `check`) | ✅ |
| 11.6 | R.2 (sem remote, `pre-push`) | ✅ |
| 11.7 | 3.3 (`ts` → fuso da config) | ✅ |
| 11.8 | 3.2 / 3.1 | 🟡 (G18) |
| 11.9, 11.10 | 1.2 (`settings.local.json` na pasta de dados; `sec/.claude/settings.json` deny-all), 0.3 (S3, S4), I.4 | ✅ |
| 12.1 | 1.6 (`--check`) | 🟡 a verificação de pré-requisitos (git, Python, Claude Code, MCP do Slack) não está nomeada (G21) |
| 12.2 | 1.6 (perguntas, `sec.toml` com `schema`), R.4 (validação) | ✅ |
| 12.3 | 1.6 (esqueleto, git de dados, trava, nunca sobrescreve) | ✅ |
| 12.4 | R.4 (3 fontes, precedência, recusa se `<data>` dentro de `sec/`) | ✅ |
| 12.5 | 1.6 (2ª execução não muda; apagar a trava → `--check` ≠ 0) | 🟡 falta "falha se houver remote na pasta de dados" (G21) |
| 12.6 | 1.6 (E2E sem Slack com `desfaz`), 4.2 | 🟡 sem medição de tempo (≤ 15 min) (G21) |
| 12.7 | 1.6 (adoção opcional), 1.4 | ✅ |
| 12.8 | R.5 (teste de reuso), R.3 | ✅ |
| 12.9 | R.4 (config ausente/inválida) | ✅ |
| 12.10 | — | ❌ atualizar o código sem tocar nos dados, e a migração de formato com prévia, estão em "Pós-MVP" (`install.sh --update`), não no backlog (G22) |
| 13.1–13.3 | R.1, R.2, R.3 | ✅ |
| 13.4 | R.4 | 🟡 mover ou reinstalar `sec/` sem perder dados não tem teste (G21) |
| 13.5 | R.5 (pessoa fictícia, sem parceiros, prefixo `nota`) | ✅ |
| 13.6 | R.5, I.2, I.3 | ✅ |
| 13.7 | R.6 (`leakcheck` sobre `sec/docs/`), 4.2 | ✅ |
| 14.1, 14.2, 14.3 | R.3, R.1 (`.gitignore`) | ✅ |
| 14.4 | R.3 (`SEC_ALLOW_PUSH=1` vale só para aquele push) | ✅ |
| 14.5, 14.6 | R.3 (`leakcheck` em conteúdo e histórico; testes que plantam dados) | ✅ |
| 14.7 | R.3 | 🟡 "não imprime o valor por inteiro" não está nos testes (G21) |
| 14.8 | R.3, "Definição de pronto" | 🟡 detectar hooks ausentes ou não executáveis não está nomeado; só a varredura final cobre (G21) |
| 14.9 | 4.4 (OK explícito, `SEC_ALLOW_PUSH=1`) | ✅ |

**Métricas do §9 → backlog:** ação externa 0 → 1.2 + I.3; diff fora do registro 0 → 1.3 (byte a byte); idempotência → 3.3, 3.4, 1.6; vazamento 0 e valores pessoais 0 → R.3, R.5, "Definição de pronto"; contagem de importação → 1.4 (fixture) e a contagem real na pasta de dados; tempo de instalação ≤ 15 min → sem item (G21); classificação ≥ 90% e correção em contexto → demo-script (2.2–3.2) e I.3; tempos de captura e do pull → I.3; uso → `git log --grep '^sec:'`; arquivos válidos → `sec.py check`.

### Lacunas restantes para o tech lead (as G1–G17 anteriores estão fechadas ou absorvidas)
Fechadas pelo backlog v3: G1 (`accounts.md`, em 2.2), G3 (deny Google, em 1.2), G4 (conflito, em 3.4), G6/G7/G8 (estado, `state/tmp/`, fuso, em 3.3), G9 (tempos, em I.3), G12 (0..N parceiros, em 1.3), G13/G14 (`install` e teste de reuso, em 1.6 e R.5), G15 (guarda, em R.3), G16 (trava nas duas pastas, em 1.2), G17 (docs genéricos, em R.6).
- **G18 (AC-3.2–3.4, 6.10, 11.8):** o roteiro genérico de demonstração deve incluir um print parcialmente ilegível (`[ilegível]`), um print com instrução dentro e uma nota `sec:` com instrução.
- **G19 (AC-5.8):** teste de que a versão do doc é gravada e que uma versão mais nova reabre a prévia.
- **G20 (AC-5.9):** definir em A5/3.4 o que fazer com `[MCP_PRIVACY_SUMMARIZED]` na leitura do doc (reduzir o escopo, nunca contornar) e testar.
- **G21 (AC-12.1, 12.5, 12.6, 13.4, 14.7, 14.8):** testes do instalador e do guarda: pré-requisitos, "falha se houver remote na pasta de dados", cronometrar uma instalação limpa (≤ 15 min, por alguém que não escreveu o código), mover `sec/` sem perder dados, o guarda não imprime o valor inteiro, e hooks ausentes ou sem permissão são detectados por `--check`.
- **G22 (AC-12.10):** trazer do "Pós-MVP" para o backlog o mínimo de atualização: depois de um `git pull` no código, os dados não mudam; mudança de formato = migração com prévia e commit reversível (a versão de formato já está em `sec.toml` `schema`).
- **Nota de PM:** a R.1 deixa a escolha da `LICENSE` para a primeira usuária (decisão dela; não está no PRD).

## 12. Execução de exemplo da primeira usuária (anexo, na pasta de dados)
As mensagens reais da Persona A (a promessa a uma contraparte, o doc de pendências, o print de arquitetura, a correção "é o …" e "o que está pendente?") e os resultados esperados nos arquivos dela são **dados pessoais**. Estão em `docs/anexo-exemplos-reais-PESSOAL.md` (a mover para `<dados>/acceptance/`, item I.2) e **não** fazem parte do repo de código. Cada caso exercita os ACs genéricos de US-1 a US-9 e é o roteiro de aceitação dela (item 4.1 do backlog); a Persona B terá o seu próprio roteiro na pasta de dados dela.
