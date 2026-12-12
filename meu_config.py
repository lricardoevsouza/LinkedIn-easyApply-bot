"""SEU ARQUIVO DE CONFIGURAÇÃO — edite SÓ este arquivo, antes de rodar."""

# Termo de busca. É colocado onde estiver {term} nas SEARCH_URLS (espaços viram "+" sozinhos).
SEARCH_TERM = "Software Engineer Java"

# País da vaga: o bot pega o geoId de cada URL das SEARCH_URLS e procura nesta lista (geoId: país).
# O país é enviado ao modelo em toda pergunta, para ele usar o bloco [COUNTRY: X] do Modelfile.
# Use o nome em inglês, igual ao do bloco. Países sem bloco no Modelfile usam o [GENERAL].
# Novo país: adicione aqui o geoId dele. URL sem geoId = "Brazil".
GEO_COUNTRIES = {
    "106057199": "Brazil",
    "101355337": "Japan",
    "105146118": "Thailand",
    "103291313": "Hong Kong",
    "101174742": "Canada",
    "105149562": "South Korea",
}

# URLs da busca do LinkedIn, com ou sem filtros. Use {term} onde vai o termo.
# O bot faz uma busca de cada vez, na ordem. Quando acabam as vagas de uma, passa para a próxima.
# Para tudo se atingir o limite diário do Easy Apply, o max_applications ou muitas falhas seguidas.
# Para desligar um país, comente a linha dele com #.
SEARCH_URLS = [
     #"https://www.linkedin.com/jobs/search/?f_AL=true&geoId=103291313&f_TPR=r2592000&keywords={term}",  # Hong Kong
     #"https://www.linkedin.com/jobs/search/?f_AL=true&geoId=105146118&f_TPR=r2592000&keywords={term}",  # Thailand
     #"https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101355337&f_TPR=r2592000&keywords={term}" + " overseas english only",  # Japan
     #"https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101174742&f_TPR=r2592000&keywords={term}",  # Canada
     #"https://www.linkedin.com/jobs/search/?f_AL=true&geoId=105149562&f_TPR=r2592000&keywords={term}",  # South Korea
     #"https://www.linkedin.com/jobs/search/?f_WT=2&f_AL=true&geoId=106057199&f_TPR=r2592000&keywords={term}",  # Brazil
     # Mesmos países com OUTROS termos (sem {term}): trazem vagas que a busca acima não mostra.
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=103291313&f_TPR=r2592000&keywords=Java+Developer",  # Hong Kong
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=103291313&f_TPR=r2592000&keywords=Spring+Boot",  # Hong Kong
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=105146118&f_TPR=r2592000&keywords=Java+Developer",  # Thailand
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=105146118&f_TPR=r2592000&keywords=Spring+Boot",  # Thailand
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101355337&f_TPR=r2592000&keywords=Java+Developer+english",  # Japan
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101174742&f_TPR=r2592000&keywords=Java+Developer",  # Canada
     "https://www.linkedin.com/jobs/search/?f_AL=true&geoId=101174742&f_TPR=r2592000&keywords=Spring+Boot",  # Canada
     "https://www.linkedin.com/jobs/search/?f_WT=2&f_AL=true&geoId=106057199&f_TPR=r2592000&keywords=Desenvolvedor+Java",  # Brazil
]

# Pula a vaga se o TÍTULO contiver alguma destas palavras/expressões (só o título é verificado). Vale SEMPRE.
# Não diferencia maiúsculas/minúsculas nem acentos, e casa a palavra inteira ("Jr" não casa com "Jrs").
SKIP_TITLE_WORDS = [
     # nível abaixo de sênior / cargos de gestão
     "Estágio",
     " Jr",
     "Júnior",
     "Pleno",
     " Pl",
     "Mid",
     "Intern",
     "Internship",
     "Graduate",
     "Fresh Grad",
     "Trainee",
     "Entry",
     "Lead",
     "Leader",
     "Manager",
     # idioma exigido
     "Japanese speaking",
     "Japanese Required",
     "N1",
     "N2",
     "Cantonese",
     "Korean speaking",
     "Korean Required",
     "TOPIK",
]

# Linguagem principal: se o TÍTULO tiver esta palavra, a vaga NUNCA é pulada pela lista SKIP_OTHER_LANGUAGES
# (ex.: "Java/Python Sênior" passa; "Python Developer" é pulada). "JavaScript" não conta como "Java".
MAIN_LANGUAGE = "Java"

# Outras linguagens / áreas: pula a vaga se o título contiver uma destas, EXCETO se também tiver MAIN_LANGUAGE.
SKIP_OTHER_LANGUAGES = [
     "Python",
     ".NET",
     "C++",
     "C#",
     "Golang",
     "KDB",
     "React",
     "Frontend",
     "Front-end",
     "Node",
     "PHP",
     "Ruby",
     "Rust",
     "iOS",
     "Android",
     "Mobile",
     "SAP",
     "SalesForce",
     "QA",
     "Data",
     "Machine Learning",
]

# Pula a vaga se o nome da EMPRESA for exatamente um destes (sem diferenciar maiúsculas/minúsculas e acentos).
SKIP_COMPANIES = [
     "CI&T",
     "Crossing hurdles",
     "Binance",
     "Jobgether"
]

# Se tiver palavras, o TÍTULO da vaga precisa conter PELO MENOS UMA delas; senão a vaga é pulada.
# Vazio ([]) = não filtra nada. Mesma regra de comparação: sem maiúsculas/acentos, palavra inteira.
REQUIRE_TITLE_WORDS = ["Java", "Backend", "Back End", "Back-end", "SW", "Software Engineer", "Fullstack", "Full-stack", "Full Stack", "Programmer", "Desenvolvedor", "Desenvolvedora", "Developer"]


# Qualquer outro campo do Config (veja config.py). Exemplos:
EXTRA = {
    # "headless": True,                 # navegador em background, sem janela (só depois de já ter logado)
     "max_applications": 100,          # limite de vagas por execução
     "max_pages": 15,                   # páginas de resultados (25 vagas cada)
    # "qa_model": "llama-job-bot",      # modelo que responde as perguntas
    # "card_selector": "div.job-card-container",   # só se a detecção automática dos cards falhar
}
