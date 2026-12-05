"""SEU ARQUIVO DE CONFIGURAÇÃO — edite SÓ este arquivo, antes de rodar."""

# Termo de busca. É colocado onde estiver {term} na SEARCH_URL (espaços viram "+" sozinhos).
SEARCH_TERM = "Software Engineer"

# País da vaga. É enviado ao modelo em toda pergunta, para ele usar o bloco [COUNTRY: X] do Modelfile.
# Use o nome em inglês, igual ao do bloco (ex.: "Brazil", "Hong Kong", "Japan").
# Países sem bloco no Modelfile usam o [GENERAL]. Vazio ("") = "Brazil".
JOB_COUNTRY = "Japan"

# URL da busca do LinkedIn, com ou sem filtros. Cole a sua aqui e use {term} onde vai o termo.
#Brazil
#SEARCH_URL = "https://www.linkedin.com/jobs/search/?f_WT=2&f_AL=true&geoId=106057199&f_TPR=r2592000&keywords={term}"

#Japan
SEARCH_URL = "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101355337&f_TPR=r2592000&keywords={term}"+" overseas english only"

#Thailand
#SEARCH_URL = "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=105146118&f_TPR=r2592000&keywords={term}"

#Hong kong
#SEARCH_URL = "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=103291313&f_TPR=r2592000&keywords={term}"

#Canada
#SEARCH_URL = "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101174742&f_TPR=r2592000&keywords={term}"

# Pula a vaga se o TÍTULO contiver alguma destas palavras/expressões (só o título é verificado).
# Não diferencia maiúsculas/minúsculas nem acentos, e casa a palavra inteira ("Jr" não casa com "Jrs").
SKIP_TITLE_WORDS = [
     "Estágio",
     " Jr",
     "Júnior",
     "Pleno",
     " Pl",
     "SAP",
     "SalesForce",
     ".NET",
     "Android",
     "Japanese speaking",
     "Japanese Required",
     "Lead",
     "Leader"
]

# Pula a vaga se o nome da EMPRESA for exatamente um destes (sem diferenciar maiúsculas/minúsculas e acentos).
SKIP_COMPANIES = [
     "CI&T",
     "Crossing hurdles",
     "Binance"
]

# Se tiver palavras, o TÍTULO da vaga precisa conter PELO MENOS UMA delas; senão a vaga é pulada.
# Vazio ([]) = não filtra nada. Mesma regra de comparação: sem maiúsculas/acentos, palavra inteira.
REQUIRE_TITLE_WORDS = ["Java", "Backend", "Back End", "Back-end", "SW", "Software Engineer", "Fullstack", "Full-stack", "Desenvolvedor", "Desenvolvedora", "Developer"]


# Qualquer outro campo do Config (veja config.py). Exemplos:
EXTRA = {
    # "max_applications": 25,           # limite de vagas por execução
    # "max_pages": 5,                   # páginas de resultados (25 vagas cada)
    # "qa_model": "llama-job-bot",      # modelo que responde as perguntas
    # "navigation": "scripted",         # "scripted" (padrão, por código) ou "agent" (LLM)
    # "card_selector": "div.job-card-container",   # só se a detecção automática dos cards falhar
}
