# LinkedIn Bot (Playwright + Ollama)

Bot que se candidata automaticamente a vagas **Easy Apply** do LinkedIn.
Um modelo local, rodando no Ollama, responde as perguntas dos formulários.

## Requisitos
- **Python 3.11+**
- **[Ollama](https://ollama.com/download)** instalado e aberto

## Passo a passo

### 1. Clonar o projeto
```bash
git clone https://github.com/lricardoevsouza/LinkedIn-easyApply-bot.git
cd LinkedIn-easyApply-bot
```

### 2. Baixar o modelo base no Ollama
O `Modelfile` usa o **qwen3.5:9b** como modelo base:
```bash
ollama pull qwen3.5:9b
```

### 3. Preencher o Modelfile com os seus dados
O bot usa o `Modelfile` para responder as perguntas dos formulários (experiência, salário, visto, links etc.).
Crie o seu a partir do exemplo:
```bash
cp Modelfile.sample Modelfile
```
Abra o `Modelfile` e troque os campos no formato `[example.campo]` pelas **suas informações pessoais**.
Por exemplo, `[example.endereco]` vira o seu endereço.
O `Modelfile.sample` é só um exemplo: você pode alterar tudo, inclusive as regras e o texto das instruções.
O `Modelfile` está no `.gitignore`. **Não suba esse arquivo.**

Estrutura do Modelfile:
- **[GENERAL]**: todas as suas informações padrão.
- **[COUNTRY: X]**: só o que muda por país (salário e moeda, visto, permissão de trabalho, presencial, aviso prévio, telefone).
  O modelo usa primeiro o bloco do país da vaga (`GEO_COUNTRIES`). O que não estiver nele vem do [GENERAL].
- O **país** decide o conteúdo da resposta. O **idioma da pergunta** decide o idioma da resposta: português → português, qualquer outro → inglês.

### 4. Criar o modelo `llama-job-bot`
```bash
ollama create llama-job-bot -f Modelfile
```
Rode esse comando de novo sempre que alterar o `Modelfile`.

### 5. Configurar a busca no `meu_config.py`
- `SEARCH_TERM`: o termo da vaga (ex.: `"Senior Java Software Engineer"`).
- `SEARCH_URLS`: lista de URLs de busca do LinkedIn. **Os filtros ficam na query string da URL.** Coloque `{term}` onde entra o termo.
  O bot faz uma busca de cada vez, na ordem; quando acabam as vagas de uma, passa para a próxima. Para tudo ao atingir o limite diário do Easy Apply, o `max_applications` ou muitas falhas seguidas.

| Parâmetro | Filtro |
|---|---|
| `f_AL=true` | apenas Easy Apply |
| `geoId=...` | localização (ex.: `106057199` = Brasil) |
| `f_WT=2` | remoto |
| `f_TPR=r2592000` | publicadas nos últimos 30 dias (`r86400` = 24h) |
| `keywords={term}` | termo de busca |

- `SKIP_TITLE_WORDS`: pula vagas cujo título contém uma destas palavras inteiras (ex.: `"Jr"`, `"Intern"`). Vale sempre.
- `MAIN_LANGUAGE` + `SKIP_OTHER_LANGUAGES`: pula vagas de outras linguagens/áreas (ex.: `"Python"`, `"React"`), **exceto** se o título também citar a linguagem principal (ex.: `"Java"`). Assim, "Java/Python Senior" passa e "Python Developer" é pulada.
- `SKIP_COMPANIES`: pula vagas destas empresas (nome exato).
- `REQUIRE_TITLE_WORDS`: se tiver palavras, só aceita vagas cujo título contém pelo menos uma delas. Vazio = sem filtro.

Os filtros ignoram maiúsculas/minúsculas e acentos. Vagas puladas por eles não são gravadas: se você mudar o filtro, elas voltam a ser consideradas.

- `GEO_COUNTRIES`: lista `geoId: país` (país em inglês, ex.: `"103291313": "Hong Kong"`). O bot lê o `geoId` de cada URL e usa o país correspondente. URL sem `geoId` = `"Brazil"`; `geoId` fora da lista = o bot para e pede para adicioná-lo.
  O país é enviado ao modelo em toda pergunta, na primeira linha: `Job location country: <país>`.

Para montar a sua URL, faça a busca no LinkedIn com os filtros que você quer, copie a URL e troque o valor de `keywords=` por `{term}`.

### 6. Executar
O `run.sh` cria o ambiente virtual (`.venv`), instala as dependências e o Chromium na primeira execução, e depois roda o bot.
```bash
bash run.sh --dry-run --max 2   # teste: não envia nenhuma candidatura
bash run.sh                     # execução real
```
Na primeira execução, uma janela do Chromium abre. Faça login no LinkedIn nela. A sessão fica salva em `browser_profile/`.

Para parar o bot: `Ctrl+C`.

## Outros comandos
| Comando | O que faz |
|---|---|
| `bash run.sh --headless` | roda sem abrir a janela do navegador (só depois de já ter feito login). Para sempre: `"headless": True` no `EXTRA` |
| `bash run.sh qa "pergunta" --options "Yes \| No" --debug` | testa só a resposta do Ollama |
| `bash run.sh qa "pergunta" --country "Japan"` | testa com outro país da vaga (só neste teste) |
| `bash run.sh clean failed needs_review` | apaga do `jobs.json` as vagas com esses status, para o bot reavaliá-las |
| `bash run.sh clean --not-applied` | apaga do `jobs.json` todas as vagas que não são `applied` |
| `.venv/bin/python -m unittest discover -s tests` | roda os testes |

## Resultados
- `data/jobs.json`: vagas processadas
- `data/qa_log.jsonl`: perguntas e respostas
- `data/execucoes.log`: um bloco por execução: data/hora de início e fim, duração, dry-run ou real, como terminou e as contagens (`applied`, `ignored_filter`, `ignored_applied`, `needs_review`...) no total e por país
- `data/answers_cache.json`: respostas reaproveitadas, **separadas por país** (a mesma pergunta pode ter respostas diferentes em cada país). **Apague este arquivo depois de alterar o Modelfile**, para o modelo responder de novo com as regras novas.
- `data/debug/`: screenshots e HTML quando algo falha

Respostas recusadas pelo formulário e perguntas sobre documentos pessoais (CPF, RG, passaporte…) nunca são inventadas: a vaga fica como `needs_review` para você revisar.
