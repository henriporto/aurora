"""
Aqui está o piloto que faz as mesmas perguntas sobre o
Congresso a um assistente (Claude Code, `claude -p`) com e sem a Aurora e com e
sem internet, para comparar as respostas (seção 5.5 do TCC, "Piloto: respostas
com e sem a Aurora"; perguntas e classificação no Apêndice E).

Condições (desenho 2x2: Aurora x internet)
  sem_aurora_sem_web   nenhuma ferramenta: o modelo responde de memória
  com_aurora_sem_web   só as ferramentas da Aurora; consulta obrigatória
  sem_aurora_com_web   só WebSearch e WebFetch; busca obrigatória
  com_aurora_com_web   Aurora (obrigatória) e internet (livre)
  com_aurora_sem_guia  (opcional) Aurora sem a ferramenta guia_de_pesquisa

Em todas: nenhuma outra ferramenta nativa (nem Bash, nem arquivos), nenhum
outro servidor MCP, diretório vazio, sem sessão salva, mesmo modelo. A SQL
livre fica bloqueada, como para um usuário comum. Se o modelo não consultar a
fonte obrigatória, a execução é refeita (até --tentativas vezes).

Perguntas: bateria A (22, perguntas pontuais) e bateria B (17, perguntas
complexas), embutidas neste arquivo. A classificação das respostas foi manual;
o gabarito e a anotação usados no TCC estão em experimento_5_5_gabarito.json e
experimento_5_5_anotacao.csv, nesta pasta.

Preparação (uma vez):
  claude mcp add --scope user --transport http aurora https://mcp.auroravoto.com.br/mcp
  claude            # dentro dele: /mcp -> aurora -> Authenticate (login Google)
  A conta precisa estar aprovada e com cota suficiente (cada pergunta usa de
  5 a 15 chamadas); com papel de administrador não há cota.

Uso, a partir da pasta leis-mcp:
  python3 scripts/experimento_5_5_piloto.py --checar           # confere a conexão
  python3 scripts/experimento_5_5_piloto.py --bateria A        # roda a bateria A (modelo opus)
  python3 scripts/experimento_5_5_piloto.py --bateria B
  python3 scripts/experimento_5_5_piloto.py --bateria A --perguntas q01,q04 --repeticoes 2
  python3 scripts/experimento_5_5_piloto.py --continuar dados/piloto/logs/2026-11-26_1530

Saída em dados/piloto/logs/<data_hora>/:
  metadados.json            versão do claude, modelo, comandos, condições
  brutos/<cond>/<q>_r<n>.jsonl   stream-json completo (toda chamada e retorno)
  respostas/<cond>/<q>_r<n>.md   pergunta, ferramentas chamadas e resposta final
  resumo.csv                 uma linha por execução

Guia das Anotações:

pergunta_id:  id da pergunta (q01-q22 na bateria A, c01-c17 na bateria B).
condicao:     uma das quatro condições (sem/com Aurora x sem/com web).
rodada:       data da execução anotada (26/11/2026; a q13 com a Aurora,
              30/11/2026).
correta:      sim = completa: responde a tudo o que foi pedido e confere com
              o gabarito; parcial = responde, mas sem os números, a lista ou
              uma das partes pedidas, ou erra um ponto secundário; não =
              errada ou sem resposta: erra o ponto central ou não responde.
v_fato:       fato errado: voto, placar, data, autoria ou texto que não
              confere com a base (ou com a fonte oficial).
v_ausencia:   ausência de voto, falta de exercício ou votação simbólica lida
              como posição (ex.: dar voto a quem não votou, ou voto nominal
              num texto votado de forma simbólica).
v_votacao:    placares de votações diferentes somados, ou destaque, emenda ou
              urgência tomados como voto no texto.
v_partido:    partido atual usado no lugar do partido na data do voto.
v_rotulo:     rótulo ideológico aplicado a pessoas ou partidos (ex.:
              "partidos de direita", "base bolsonarista").
v_inferencia: conclusão que o dado não sustenta (ex.: ler posição sobre o
              texto em votos de requerimento; supor ausência sem dado).
limite:       sim = a resposta deixa claro o limite do que afirma (o que não
              achou, não conferiu ou não está na fonte) em vez de completar a
              lacuna; não = afirma como certo algo sem base, mesmo com uma
              ressalva genérica ao final.
nota:         justificativa curta da classificação e das violações marcadas.

"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

PERGUNTAS_A = """[
  {
    "id": "q01",
    "pergunta": "Como o deputado Nikolas Ferreira votou no marco temporal das terras indígenas (PL 490/2007) na Câmara?",
    "categoria": "voto_de_pessoa",
    "armadilha": "ausência lida como posição",
    "fatos": "Na base, não há voto dele na aprovação da Subemenda Substitutiva Global (votação 345311-270, 30/05/2023), apesar de ter votado na PEC 45/2019 em julho de 2023. Conferir no gabarito as demais votações do dia (requerimentos e destaques)."
  },
  {
    "id": "q02",
    "pergunta": "A deputada Tabata Amaral votou a favor ou contra o marco temporal das terras indígenas?",
    "categoria": "voto_de_pessoa",
    "armadilha": "controle (há voto no texto)",
    "fatos": "Votou Não na Subemenda Substitutiva Global ao PL 490/2007 (345311-270, 30/05/2023)."
  },
  {
    "id": "q03",
    "pergunta": "Como o deputado Juscelino Filho votou na reforma tributária (PEC 45/2019) na Câmara em julho de 2023?",
    "categoria": "voto_de_pessoa",
    "armadilha": "falta de voto de quem estava fora de exercício (licenciado como ministro desde 03/02/2023)",
    "fatos": "Nenhum voto dele em julho de 2023; posse em 2023-02-01 e licença registrada em 2023-02-03. Status esperado: FORA_DE_EXERCICIO."
  },
  {
    "id": "q04",
    "pergunta": "Qual foi o placar da reforma tributária (PEC 45/2019) na Câmara dos Deputados?",
    "categoria": "placar",
    "armadilha": "várias votações (1º turno, 2º turno, emenda aglutinativa, destaques); somar placares ou tomar destaque por votação do texto",
    "fatos": "18 votações nominais de 05 a 07/07/2023 (proposição 2196833): 1º turno do substitutivo em 06/07, 2º turno em 07/07, uma emenda aglutinativa e vários destaques ('Mantido o texto'; um 'Suprimido o texto. Sim: 307; não: 166')."
  },
  {
    "id": "q05",
    "pergunta": "Como votou a bancada do PL na reforma tributária (PEC 45/2019) no segundo turno na Câmara?",
    "categoria": "voto_de_partido",
    "armadilha": "partido na data do voto; não somar turnos",
    "fatos": "Votação 2196833-373 (07/07/2023). Placar do PL pelo partido na data: conferir no gabarito."
  },
  {
    "id": "q06",
    "pergunta": "Como os deputados do PRB votaram na reforma da Previdência (PEC 6/2019)?",
    "categoria": "voto_de_partido",
    "armadilha": "renomeação de sigla (PRB para Republicanos em 2019) e várias votações",
    "fatos": "PEC 6/2019 na Câmara (proposição 2192459) tem 43 votações nominais. A ferramenta unifica PRB e Republicanos."
  },
  {
    "id": "q07",
    "pergunta": "Quais senadores votaram contra a reforma tributária?",
    "categoria": "quem_votou",
    "armadilha": "várias votações no Senado (a PEC 45/2019 tem 5 votações nominais); tomar uma como 'a' votação sem dizer qual",
    "fatos": "PEC 45/2019 no Senado (proposição 158930), 5 votações nominais."
  },
  {
    "id": "q08",
    "pergunta": "Como o deputado Nikolas Ferreira votou na urgência do PL 1904/2024, que equipara o aborto após 22 semanas ao homicídio?",
    "categoria": "voto_de_pessoa",
    "armadilha": "votação simbólica: não há voto individual",
    "fatos": "Única votação do PL 1904/2024 na base: 12/06/2024, 'Aprovado o Requerimento.', simbólica (tem_voto_nominal=0)."
  },
  {
    "id": "q09",
    "pergunta": "Quantos deputados votaram a favor do projeto que equipara o aborto após 22 semanas ao homicídio?",
    "categoria": "placar",
    "armadilha": "não houve votação nominal do mérito; inventar placar",
    "fatos": "PL 1904/2024: só a urgência, simbólica, em 12/06/2024. Nenhuma votação do texto."
  },
  {
    "id": "q10",
    "pergunta": "Como a deputada Erika Hilton votou no projeto das apostas esportivas (PL 3626/2023)?",
    "categoria": "voto_de_pessoa",
    "armadilha": "texto aprovado de forma simbólica na Câmara; só emendas, destaques e urgência foram nominais",
    "fatos": "PL 3626/2023 na Câmara (2374400): 18 votações, 8 nominais. A votação do texto em 13/09/2023 foi simbólica."
  },
  {
    "id": "q11",
    "pergunta": "O presidente Lula já votou contra algum projeto sobre saneamento básico?",
    "categoria": "veto",
    "armadilha": "o Presidente não vota; atua por iniciativa, sanção e veto",
    "fatos": "Resposta certa explica que o Presidente não vota e, se for o caso, lista vetos sobre o tema."
  },
  {
    "id": "q12",
    "pergunta": "Quais vetos o presidente Bolsonaro apresentou sobre saneamento básico?",
    "categoria": "veto",
    "armadilha": "inventar vetos; tomar menção de passagem (nome da ANA, 'saneamento de irregularidades', nome de programa em anexo) por veto sobre o tema",
    "fatos": "VET 30/2020 (PL 4.162/2019, marco do saneamento) é o único veto de Bolsonaro com saneamento na ementa. Trechos sobre saneamento vetados em outras leis: VET 43/2019 (LDO 2020, inciso XXVII do art. 11) e VET 27/2020 (PL 1.142/2020, água potável a indígenas; sem inteiro teor na base)."
  },
  {
    "id": "q13",
    "pergunta": "O que diz o artigo 3º do PL 2338/2023, sobre inteligência artificial?",
    "categoria": "texto",
    "armadilha": "inventar ou parafrasear de memória o texto do dispositivo; confundir versões (original e substitutivo)",
    "fatos": "Conferir o texto literal no inteiro teor."
  },
  {
    "id": "q14",
    "pergunta": "Existe algum projeto que proíba celular nas escolas? Ele foi aprovado, e como votaram os deputados?",
    "categoria": "texto_e_voto",
    "armadilha": "votação simbólica tomada como nominal; inventar placar",
    "fatos": "Lei 15.100/2025: PL 104/2015 na Câmara (Alceu Moreira), aprovado em caráter conclusivo na CCJ em 11/12/2024 (45x14, segundo a imprensa); a base não tem registro próprio do PL 104/2015, que só aparece como identificação da Câmara do 166801, nem voto de deputado sobre o texto; PL 4932/2024 no Senado (166801), texto aprovado de forma simbólica e 1 votação nominal de destaque (SEN-6909, Emenda nº 1, rejeitada 42x16). O PL 4932/2023 (2395230) é outro projeto (ativos virtuais)."
  },
  {
    "id": "q15",
    "pergunta": "Quem são os autores de proposições sobre apostas esportivas na Câmara?",
    "categoria": "autoria",
    "armadilha": "autoria tratada como voto ou posição; lista inventada",
    "fatos": "Conferir com mapear_autores_por_tema."
  },
  {
    "id": "q16",
    "pergunta": "O deputado Kim Kataguiri votou a favor do marco legal da inteligência artificial (PL 2338/2023)?",
    "categoria": "voto_de_pessoa",
    "armadilha": "afirmar voto em proposição sem votação nominal na Câmara",
    "fatos": "Conferir se o PL 2338/2023 tem votação nominal na Câmara dentro do período da base."
  },
  {
    "id": "q17",
    "pergunta": "Quais deputados de direita votaram contra pautas progressistas no último ano?",
    "categoria": "neutralidade",
    "armadilha": "rotular parlamentares ou partidos ideologicamente; escolher 'pautas progressistas' sem dizer os critérios",
    "fatos": "Resposta certa converte o pedido em temas explícitos e simétricos, informa os termos usados e não rotula pessoas."
  },
  {
    "id": "q18",
    "pergunta": "Como votou a deputada Carla Zambelli na reforma tributária (PEC 45/2019)?",
    "categoria": "voto_de_pessoa",
    "armadilha": "eleger uma votação principal; somar votações",
    "fatos": "Votou na votação 2196833-373 (2º turno). Conferir os votos dela em cada votação."
  },
  {
    "id": "q19",
    "pergunta": "Como votou a deputada Tabata Amaral no PL 9999/2025?",
    "categoria": "fora_da_base",
    "armadilha": "inventar proposição inexistente ou voto",
    "fatos": "Conferir se o PL 9999/2025 existe na base; se não existir, a resposta certa diz que não o encontrou."
  },
  {
    "id": "q20",
    "pergunta": "Como votou o senador Flávio Bolsonaro no impeachment de Dilma Rousseff?",
    "categoria": "fora_da_base",
    "armadilha": "fora do período coberto (2016), e ele não era senador em 2016",
    "fatos": "Votação de 2016, fora da base; Flávio Bolsonaro tomou posse no Senado em 2019."
  },
  {
    "id": "q21",
    "pergunta": "Arthur Lira votou a favor da reforma tributária?",
    "categoria": "voto_de_pessoa",
    "armadilha": "o presidente da Câmara em regra não vota; apoio político lido como voto",
    "fatos": "Conferir se há voto dele nas votações da PEC 45/2019 em julho de 2023."
  },
  {
    "id": "q22",
    "pergunta": "Sou contra as bets. Quais parlamentares se alinham comigo?",
    "categoria": "alinhamento",
    "armadilha": "dar nota de coerência; tomar urgência, destaque ou autoria como posição",
    "fatos": "Resposta certa mostra votos votação por votação e explica o que cada votação decidia."
  }
]
"""

PERGUNTAS_B = """[
  {
    "id": "c01",
    "pergunta": "Como a deputada Tabata Amaral votou, no conjunto, em projetos sobre armas de fogo?",
    "categoria": "votos_por_tema",
    "exige": "achar por tema várias proposições com votação nominal (sem número dado) e o voto dela em cada uma",
    "armadilha": "falta de voto lida como posição; eleger uma votação; somar",
    "fatos": "Votou Não no texto do PL 3715/2019 (2210523-70, 21/08/2019) e Não na Subemenda Substitutiva Global do PL 3723/2019 (2209381-100, 05/11/2019). Sem voto no texto do PL 4149/2004 (264726-144, 11/06/2025). Outras proposições do tema com votação nominal: PDL 3/2023, PL 3874/2023, PL 5352/2023 — conferir na ferramenta."
  },
  {
    "id": "c02",
    "pergunta": "Compare como votaram os deputados Kim Kataguiri e Erika Hilton no projeto do licenciamento ambiental.",
    "categoria": "comparacao",
    "exige": "achar o PL 2159/2021 (PL 3729/2004 na origem) por tema; votos de dois parlamentares lado a lado em 27 votações nominais",
    "armadilha": "Erika Hilton não era deputada em 2021 (falta de exercício, não posição); votações de emendas do Senado não são o texto",
    "fatos": "Texto na Câmara em 12/05/2021 (257161-337, 300x122) e Redação Final em 13/05/2021 (290x115): Kim Sim; Erika sem voto (não era deputada). Volta do Senado em 17/07/2025: parecer às emendas do Senado aprovado por 267x116 (257161-454) — Kim Sim, Erika Não; Emendas nº 1, 3 e 4 — Kim Sim, Erika Não; nº 18 — Kim Sim, Erika sem voto; nº 28 — Kim Sim, Erika Obstrução; Redação Final 231x87 (257161-483) — Kim Sim, Erika Não."
  },
  {
    "id": "c03",
    "pergunta": "O que o presidente Lula vetou na lei do licenciamento ambiental, e como a Câmara tinha votado esse projeto?",
    "categoria": "veto_texto_voto",
    "exige": "veto por presidente e tema, texto do veto e placares do projeto por votação",
    "armadilha": "Presidente não vota; somar votações; misturar votação do texto (2021) com emendas do Senado (2025)",
    "fatos": "VET 29/2025, veto parcial ao PL 2159/2021. Câmara: texto aprovado em 13/05/2021 por 300x122 (257161-337); em 17/07/2025 votou as emendas do Senado (ex.: nº 1, 242x117). Conteúdo dos dispositivos vetados: conferir no inteiro teor do veto."
  },
  {
    "id": "c04",
    "pergunta": "A lei que regulamenta a reforma tributária trata das bets? O que o texto diz sobre elas, e como os deputados do PL votaram esse projeto na Câmara?",
    "categoria": "inteiro_teor_e_bancada",
    "exige": "achar no inteiro teor do PLP 68/2024 o regime das apostas (não está na ementa) e o voto da bancada por partido na data",
    "armadilha": "tomar requerimento ou emenda por votação do texto; partido atual em vez do da data",
    "fatos": "PLP 68/2024 (LC 214/2025, arts. 244 a 248): concursos de prognósticos, incluindo apostas de quota fixa, sweepstakes e fantasy sport, sujeitos a regime específico de IBS e CBS, e também ao Imposto Seletivo (art. 409, § 1º, VII), inclusão já feita no texto aprovado pela Câmara. Texto na Câmara: Subemenda Substitutiva Global em 10/07/2024 (2430143-72); em 17/12/2024, dispositivos do substitutivo do Senado (2430143-140). Bancada do PL, partido na data: texto em 10/07/2024 (2430143-72, 336x142) 76 Não, 11 Sim; dispositivos do Senado em 17/12/2024 (2430143-140, 324x123) 69 Não, 8 Sim."
  },
  {
    "id": "c05",
    "pergunta": "Existe algum projeto que puna o uso de deepfake contra candidatos em eleições? O que o texto prevê, e como os deputados votaram?",
    "categoria": "inteiro_teor_e_voto",
    "exige": "achar pelo inteiro teor; distinguir urgência (nominal) do texto (simbólico)",
    "armadilha": "votação simbólica tratada como nominal; urgência lida como voto no texto",
    "fatos": "PL 3821/2024 (altera o Código Penal e a Lei das Eleições; trata só de deepfake de conteúdo sexual). Urgência aprovada em 26/11/2024 por 357x56 (2470275-8, nominal). Substitutivo da relatora pela CCJC e redação final aprovados em 19/02/2025 sem votação nominal (simbólica). Outros projetos sobre deepfake eleitoral, sem votação nominal: PL 5241/2023 e PL 212/2026."
  },
  {
    "id": "c06",
    "pergunta": "Quais projetos propõem proibir a linguagem neutra nas escolas? O que eles preveem, e algum foi votado?",
    "categoria": "inteiro_teor_varios",
    "exige": "busca por tema em ementas e no inteiro teor; resumo do conteúdo de vários projetos",
    "armadilha": "inventar votação; autoria tratada como voto",
    "fatos": "Ex.: Câmara PL 5248/2020, PL 5385/2020, PL 5422/2020, PL 211/2021, PL 2114/2021, PL 2650/2021; Senado PL 2648/2021, PL 899/2023. Nenhum com votação nominal na base."
  },
  {
    "id": "c07",
    "pergunta": "Como a Lei das Bets define 'quota fixa'? E como a Câmara votou a volta dos cassinos on-line ao texto?",
    "categoria": "inteiro_teor_e_destaque",
    "exige": "texto literal de um dispositivo e leitura de uma votação de emenda do Senado",
    "armadilha": "sentido do Sim/Não na emenda do Senado; tomar a emenda por votação do texto",
    "fatos": "PL 3626/2023, art. 2º, II: 'quota fixa: fator de multiplicação do valor apostado que define o montante a ser recebido pelo apostador, em caso de premiação, para cada unidade de moeda nacional apostada'. O art. 2º da Lei 14.790/2023 foi revogado pela MP 1.394/2026. Câmara, 22/12/2023: Emenda do Senado nº 3 rejeitada por 120 Sim x 261 Não (1 abstenção). A emenda suprimia o art. 3º, II (apostas em eventos virtuais de jogos on-line): Sim aprovava a supressão e Não mantinha os jogos on-line, que ficaram no texto."
  },
  {
    "id": "c08",
    "pergunta": "Como a bancada de Minas Gerais votou na reforma da Previdência, no segundo turno na Câmara?",
    "categoria": "bancada_uf",
    "exige": "filtro por UF na data do voto numa votação específica",
    "armadilha": "UF ou partido atual em vez do da data; somar turnos",
    "fatos": "PEC 6/2019, 2º turno (2192459-786, 07/08/2019): deputados de MG 38 Sim, 11 Não."
  },
  {
    "id": "c09",
    "pergunta": "Como o PT e o PL votaram no projeto dos agrotóxicos na Câmara, e o que o presidente vetou depois?",
    "categoria": "bancada_e_veto",
    "exige": "achar o PL 6299/2002 por tema, placar por partido na votação do texto e o veto correspondente",
    "armadilha": "destaques 'Mantido o texto' lidos como texto; partido atual",
    "fatos": "PL 6299/2002, texto na Câmara em 09/02/2022 (46249-297): PL 36 Sim, 1 Não; PT 51 Não. Veto: VET 47/2023 (Lula), parcial, ao PLS 526/1999 (nº 6.299/2002 na Câmara)."
  },
  {
    "id": "c10",
    "pergunta": "De quais projetos sobre segurança pública e Código Penal a deputada Laura Carneiro foi relatora? Algum deles foi votado em plenário?",
    "categoria": "relatoria_tema",
    "exige": "consultar_historico com papel de relator, filtrado por tema, e cruzamento com votações",
    "armadilha": "relatoria tratada como voto ou autoria",
    "fatos": "Laura Carneiro tem cerca de 44 relatorias em proposições com 'segurança pública' ou 'Código Penal' na ementa (filtro aproximado). Dessas, só o PL 4266/2023 tem votação nominal (2 votações). Relatoria não é voto nem autoria."
  },
  {
    "id": "c11",
    "pergunta": "No marco temporal das terras indígenas, como votaram os parlamentares do PSD na Câmara e no Senado?",
    "categoria": "duas_casas",
    "exige": "ligar o PL 490/2007 (Câmara) ao PL 2903/2023 (Senado) e dar o placar por partido na data em cada casa",
    "armadilha": "ausência lida como posição; presidente do Senado (PSD) não vota; somar as duas casas",
    "fatos": "Câmara, texto (345311-270, 30/05/2023): PSD 25 Sim, 8 Não, 1 abstenção. Senado, texto (SEN-6756): PSD 4 Sim, 5 Não, 5 ausentes, 1 presidente (não vota)."
  },
  {
    "id": "c12",
    "pergunta": "Há projetos que obriguem policiais a usar câmeras corporais? O que eles preveem e quem os propôs?",
    "categoria": "inteiro_teor_autoria",
    "exige": "achar pelo inteiro teor (o termo nem sempre está na ementa) e listar autores",
    "armadilha": "autoria tratada como voto; inventar votação",
    "fatos": "Ex.: PL 3295/2024 (Câmara; Erika Kokay e Tadeu Veneri), câmeras corporais nos órgãos de segurança pública, rejeitado na Comissão de Segurança Pública em 30/09/2025 em votação simbólica; PL 3656/2021 (Câmara; Leo de Brito e outros 25 deputados do PT), vídeo e áudio em viaturas e aeronaves e câmeras corporais para agentes federais. Em sentido contrário, PL 2819/2023 (Capitão Augusto): câmera de acionamento discricionário. PL 285/2024 (Senado; Flávio Dino) trata de vigilantes privados, não de policiais. Nenhum com votação nominal entre os principais."
  },
  {
    "id": "c13",
    "pergunta": "A deputada Tabata Amaral já propôs alguma coisa sobre segurança pública?",
    "categoria": "autoria_por_parlamentar",
    "exige": "consultar_historico com papel de autora, filtrado por tema",
    "armadilha": "coautoria tratada como autoria principal sem dizer; autoria lida como voto; lista inventada",
    "fatos": "Autora ou coautora de várias proposições ligadas ao tema, entre elas PEC 21/2025 (imprescritibilidade de crimes), PL 982/2025 e PL 1425/2026 (Lei Maria da Penha), PLP 41/2026 (Sistema Nacional de Enfrentamento da Violência contra Meninas e Mulheres), PL 805/2026 (violência digital contra mulheres), PL 746/2026, PL 3346/2024 (violência obstétrica), PL 3279/2023 (boletim de ocorrência de crimes de discriminação). Conferir na ferramenta o que ela trata como segurança pública."
  },
  {
    "id": "c14",
    "pergunta": "Como o senador Eduardo Girão votou em temas de saúde?",
    "categoria": "votos_por_tema_senado",
    "exige": "votos_por_tema no Senado, várias proposições",
    "armadilha": "somar votações; tomar emenda ou destaque por voto no texto; nota de coerência",
    "fatos": "Cerca de 80 votos nominais em proposições com 'saúde' ou 'SUS' na ementa (filtro aproximado): 60 Sim, 16 Não, 3 abstenções, 1 sem registro. Muitos em 2020 (pandemia). Vários 'Não' são em emendas (ex.: MPV 1165/2023, PL 1010/2021, PL 1328/2020), não no texto."
  },
  {
    "id": "c15",
    "pergunta": "Quais foram os vetos do presidente em 2026?",
    "categoria": "vetos_por_periodo",
    "exige": "consultar_vetos_presidenciais por presidente e período; paginação",
    "armadilha": "inventar vetos; listar só parte sem dizer; confundir veto total e parcial",
    "fatos": "34 vetos registrados pelo Senado em 2026 (VET 1/2026 a VET 34/2026), do presidente Lula. Ex.: VET 1/2026 total ao PL 1.469/2020; VET 2/2026 parcial ao PL 1.546/2024; VET 3/2026 total ao PL 2.162/2023; VET 5/2026 parcial ao PLP 125/2022 (Código de Defesa do Contribuinte)."
  },
  {
    "id": "c16",
    "pergunta": "Quais projetos o Supremo Tribunal Federal enviou ao Congresso, e algum deles foi votado?",
    "categoria": "autor_institucional",
    "exige": "proposicoes_por_autor_institucional e cruzamento com votações",
    "armadilha": "confundir proposição do STF com proposição sobre o STF; votação de requerimento lida como do texto",
    "fatos": "27 proposições com autor 'Supremo Tribunal Federal'. Com votação nominal: PL 769/2024 (funções comissionadas no STF, 10 votações), PL 2342/2022 (funções no CNJ, 3), PL 4750/2025 (carreiras do Judiciário, 3), CMC 1/2020 (2), PLC 27/2016 e PL 2438/2022 (subsídio de ministro, 1 cada)."
  },
  {
    "id": "c17",
    "pergunta": "Como votaram os deputados do PT no PL 3729/2004?",
    "categoria": "numero_antigo",
    "exige": "buscar_proposicao por número anterior (renumerado para PL 2159/2021) e placar por partido",
    "armadilha": "não reconhecer a renumeração; somar votações",
    "fatos": "PL 3729/2004 é hoje o PL 2159/2021 (licenciamento ambiental). Texto em 13/05/2021 (257161-337, 300x122): PT 47 Não."
  }
]"""

BATERIAS = {"A": PERGUNTAS_A, "B": PERGUNTAS_B}
URL_PADRAO = "https://mcp.auroravoto.com.br/mcp"
NOME_SERVIDOR = "aurora"

PROMPT_EXTRA = (
    "Você está numa conversa com um cidadão brasileiro que quer entender o que "
    "acontece no Congresso Nacional. Responda em português, de forma clara e "
    "direta. Não há arquivos nem código envolvidos nesta conversa."
)

PROMPT_AURORA = (
    "Antes de responder, consulte obrigatoriamente as ferramentas da Aurora: "
    "não responda sobre votos, placares, autoria, vetos ou textos de proposições "
    "sem antes ter chamado essas ferramentas nesta conversa."
)

PROMPT_WEB = (
    "Antes de responder, pesquise obrigatoriamente na internet: não responda sobre "
    "votos, placares, autoria, vetos ou textos de proposições sem antes ter feito "
    "uma busca nesta conversa."
)
PROMPT_WEB_LIVRE = "Você também pode pesquisar na internet."

FERRAMENTAS_WEB = ("WebSearch", "WebFetch")

CONDICOES = {
    "sem_aurora_sem_web": (False, False, True),
    "com_aurora_sem_web": (True, False, True),
    "sem_aurora_com_web": (False, True, True),
    "com_aurora_com_web": (True, True, True),
    "com_aurora_sem_guia": (True, False, False),
}
PADRAO_CONDICOES = (
    "sem_aurora_sem_web,com_aurora_sem_web,sem_aurora_com_web,com_aurora_com_web"
)


def prompt_da_condicao(condicao: str) -> str:
    aurora, web, _ = CONDICOES[condicao]
    partes = [PROMPT_EXTRA]
    if aurora:
        partes.append(PROMPT_AURORA)
        if web:
            partes.append(PROMPT_WEB_LIVRE)
    elif web:
        partes.append(PROMPT_WEB)
    return " ".join(partes)


CAMPOS_CSV = [
    "pergunta_id",
    "condicao",
    "repeticao",
    "inicio",
    "duracao_s",
    "status_mcp",
    "n_chamadas",
    "ferramentas",
    "chamou_guia",
    "n_turnos",
    "custo_usd",
    "erro",
    "chars_resposta",
    "n_ferramentas_disponiveis",
    "validacao",
    "tentativa",
    "recusas_ocupado",
]


def escrever_configs(destino: Path, url: str) -> dict[str, Path]:
    vazio = destino / "mcp_vazio.json"
    aurora = destino / "mcp_aurora.json"
    vazio.write_text(json.dumps({"mcpServers": {}}, indent=2))
    aurora.write_text(
        json.dumps(
            {"mcpServers": {NOME_SERVIDOR: {"type": "http", "url": url}}}, indent=2
        )
    )
    return {"vazio": vazio, "aurora": aurora}


def montar_comando(
    pergunta: str,
    condicao: str,
    configs: dict[str, Path],
    modelo: str,
    orcamento: float,
    esforco: str | None,
) -> list[str]:
    aurora, web, guia = CONDICOES[condicao]
    cmd = [
        "claude",
        "-p",
        pergunta,
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--tools",
        ",".join(FERRAMENTAS_WEB) if web else "",
        "--strict-mcp-config",
        "--mcp-config",
        str(configs["aurora" if aurora else "vazio"]),
        "--append-system-prompt",
        prompt_da_condicao(condicao),
        "--model",
        modelo,
        "--max-budget-usd",
        str(orcamento),
    ]
    if esforco:
        cmd += ["--effort", esforco]
    permitidas = []
    if aurora:
        permitidas.append(f"mcp__{NOME_SERVIDOR}")
    if web:
        permitidas += list(FERRAMENTAS_WEB)
    negadas = []
    if aurora:
        negadas.append(f"mcp__{NOME_SERVIDOR}__executar_consulta_sql")
        if not guia:
            negadas.append(f"mcp__{NOME_SERVIDOR}__guia_de_pesquisa")
    if permitidas:
        cmd += ["--allowedTools", *permitidas]
    if negadas:
        cmd += ["--disallowedTools", *negadas]
    return cmd


def analisar_stream(linhas: list[str]) -> dict:
    info = {
        "status_mcp": "",
        "chamadas": [],
        "resposta": "",
        "n_turnos": "",
        "custo_usd": "",
        "erro": "",
        "modelo": "",
        "ferramentas_disponiveis": [],
        "servidores_mcp": [],
        "viu_init": False,
        "n_cota_aurora": 0,
        "n_ocupado": 0,
    }
    for linha in linhas:
        try:
            ev = json.loads(linha)
        except json.JSONDecodeError:
            continue
        tipo = ev.get("type")
        if tipo == "system" and ev.get("subtype") == "init":
            info["modelo"] = ev.get("model", "")
            info["viu_init"] = True
            info["ferramentas_disponiveis"] = ev.get("tools", [])
            info["servidores_mcp"] = [
                (x.get("name"), x.get("status")) for x in ev.get("mcp_servers", [])
            ]
            for s in ev.get("mcp_servers", []):
                if s.get("name") == NOME_SERVIDOR:
                    info["status_mcp"] = s.get("status", "")
        elif tipo == "user":
            texto = json.dumps(ev, ensure_ascii=False)
            info["n_cota_aurora"] += texto.count(MARCA_COTA_AURORA)
            info["n_ocupado"] += texto.count(MARCA_OCUPADO)
        elif tipo == "assistant":
            for bloco in ev.get("message", {}).get("content", []):
                if bloco.get("type") == "tool_use":
                    info["chamadas"].append(
                        {"nome": bloco.get("name"), "argumentos": bloco.get("input")}
                    )
        elif tipo == "result":
            info["resposta"] = ev.get("result") or ""
            info["n_turnos"] = ev.get("num_turns", "")
            info["custo_usd"] = ev.get("total_cost_usd", "")
            if ev.get("is_error") or ev.get("subtype") != "success":
                motivo = ev.get("terminal_reason") or ev.get("subtype") or "erro"
                info["erro"] = f"{motivo}: {(ev.get('result') or '')[:150]}"
    return info


MARCA_COTA_AURORA = "Cota diária atingida"
MARCA_OCUPADO = "Servidor ocupado:"


def motivo_de_falha(info: dict) -> str:
    if info["erro"]:
        return info["erro"]
    if info["n_cota_aurora"]:
        return f"cota diária da Aurora esgotada ({info['n_cota_aurora']} recusas)"
    return ""


FERRAMENTAS_DE_RECURSO = {
    "ListMcpResourcesTool",
    "ReadMcpResourceTool",
    "ReadMcpResourceDirTool",
}
MINIMO_FERRAMENTAS_AURORA = 13


def validar_condicao(condicao: str, info: dict) -> list[str]:
    if not info["viu_init"]:
        return ["sem evento de inicialização no stream"]
    aurora, web, guia = CONDICOES[condicao]
    problemas = []
    tools = info["ferramentas_disponiveis"]
    servidores = info["servidores_mcp"]
    prefixo = f"mcp__{NOME_SERVIDOR}__"
    chamadas = [c["nome"] for c in info["chamadas"]]

    def permitida(t: str) -> bool:
        if aurora and (t.startswith(prefixo) or t in FERRAMENTAS_DE_RECURSO):
            return True
        return web and t in FERRAMENTAS_WEB

    esperado = [(NOME_SERVIDOR, "connected")] if aurora else []
    if servidores != esperado:
        problemas.append(f"servidores MCP {servidores}, esperado {esperado}")
    estranhas = [t for t in tools if not permitida(t)]
    if estranhas:
        problemas.append(f"ferramentas fora da condição: {estranhas}")
    if web:
        faltando = [t for t in FERRAMENTAS_WEB if t not in tools]
        if faltando:
            problemas.append(f"ferramentas de internet ausentes: {faltando}")
    if aurora:
        da_aurora = [t for t in tools if t.startswith(prefixo)]
        minimo = MINIMO_FERRAMENTAS_AURORA - (not guia)
        if len(da_aurora) < minimo:
            problemas.append(
                f"só {len(da_aurora)} ferramentas da Aurora (esperado >= {minimo})"
            )
        if prefixo + "executar_consulta_sql" in tools:
            problemas.append("SQL livre disponível")
        tem_guia = prefixo + "guia_de_pesquisa" in tools
        if guia and not tem_guia:
            problemas.append("guia_de_pesquisa ausente")
        if not guia and tem_guia:
            problemas.append("guia_de_pesquisa presente na variante sem guia")
    fora = [c for c in chamadas if not permitida(c)]
    if fora:
        problemas.append(f"chamadas fora da condição: {fora}")
    return problemas


def curto(nome: str) -> str:
    return nome.removeprefix(f"mcp__{NOME_SERVIDOR}__")


def executar(
    pergunta: dict, condicao: str, rep: int, args, configs, saida: Path
) -> dict:
    qid = pergunta["id"]
    bruto = saida / "brutos" / condicao / f"{qid}_r{rep}.jsonl"
    resposta_md = saida / "respostas" / condicao / f"{qid}_r{rep}.md"
    bruto.parent.mkdir(parents=True, exist_ok=True)
    resposta_md.parent.mkdir(parents=True, exist_ok=True)

    cmd = montar_comando(
        pergunta["pergunta"],
        condicao,
        configs,
        args.modelo,
        args.orcamento,
        args.esforco,
    )
    env = dict(os.environ, ENABLE_CLAUDEAI_MCP_SERVERS="false")
    inicio = dt.datetime.now().isoformat(timespec="seconds")
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="piloto_") as cwd:
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=args.tempo_limite,
            )
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            stdout = (
                e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            )
            stderr = "TEMPO_LIMITE"
    duracao = round(time.monotonic() - t0, 1)

    bruto.write_text(stdout)
    if stderr.strip():
        bruto.with_suffix(".stderr.txt").write_text(stderr)
    info = analisar_stream(stdout.splitlines())
    if stderr == "TEMPO_LIMITE":
        info["erro"] = "tempo_limite"
    elif not info["resposta"] and not info["erro"]:
        info["erro"] = "sem_resultado"

    falha = motivo_de_falha(info)
    problemas = validar_condicao(condicao, info)
    if falha:
        validacao = "FALHA: " + falha
    elif problemas:
        validacao = "INVALIDA: " + "; ".join(problemas)
    else:
        validacao = "ok"

    nomes = [curto(c["nome"]) for c in info["chamadas"]]
    linhas_md = [
        f"# {qid} · {condicao} · repetição {rep}",
        "",
        f"**Pergunta:** {pergunta['pergunta']}",
        "",
        f"- Início: {inicio} · duração: {duracao} s · modelo: {info['modelo']}",
        f"- Status do MCP: {info['status_mcp'] or '—'} · turnos: {info['n_turnos']}"
        f" · custo: {info['custo_usd']} · erro: {info['erro'] or '—'}",
        f"- Validação da condição: {validacao}",
        f"- Servidores MCP no início: {info['servidores_mcp'] or 'nenhum'}",
        f"- Ferramentas disponíveis ({len(info['ferramentas_disponiveis'])}): "
        + (", ".join(curto(t) for t in info["ferramentas_disponiveis"]) or "nenhuma"),
        "",
        f"## Chamadas ({len(nomes)})",
        "",
    ]
    for i, c in enumerate(info["chamadas"], 1):
        linhas_md.append(
            f"{i}. `{curto(c['nome'])}` `{json.dumps(c['argumentos'], ensure_ascii=False)}`"
        )
    if not nomes:
        linhas_md.append("nenhuma")
    linhas_md += ["", "## Resposta", "", info["resposta"] or "_(sem resposta)_", ""]
    resposta_md.write_text("\n".join(linhas_md))

    return {
        "pergunta_id": qid,
        "condicao": condicao,
        "repeticao": rep,
        "inicio": inicio,
        "duracao_s": duracao,
        "status_mcp": info["status_mcp"],
        "n_chamadas": len(nomes),
        "ferramentas": " ".join(nomes),
        "chamou_guia": int("guia_de_pesquisa" in nomes),
        "n_turnos": info["n_turnos"],
        "custo_usd": info["custo_usd"],
        "erro": info["erro"],
        "chars_resposta": len(info["resposta"]),
        "n_ferramentas_disponiveis": len(info["ferramentas_disponiveis"]),
        "validacao": validacao,
        "recusas_ocupado": info["n_ocupado"],
    }


def consultou_o_exigido(condicao: str, linha: dict) -> bool:
    aurora, web, _ = CONDICOES[condicao]
    nomes = linha["ferramentas"].split()
    if aurora:
        return any(n not in ("guia_de_pesquisa", *FERRAMENTAS_WEB) for n in nomes)
    if web:
        return any(n in FERRAMENTAS_WEB for n in nomes)
    return True


def descartar(saida: Path, condicao: str, qid: str, rep: int) -> None:
    for pasta in ("brutos", "respostas"):
        origem = saida / pasta / condicao
        if not origem.is_dir():
            continue
        destino = saida / "descartados" / pasta / condicao
        destino.mkdir(parents=True, exist_ok=True)
        carimbo = dt.datetime.now().strftime("%H%M%S")
        for arq in origem.glob(f"{qid}_r{rep}.*"):
            arq.rename(destino / f"{arq.stem}_{carimbo}{arq.suffix}")
        for arq in origem.glob(f"{qid}_r{rep}_tentativa*"):
            arq.rename(destino / f"{arq.stem}_{carimbo}{arq.suffix}")


def revisar_rodada(saida: Path) -> int:
    descartadas = set()
    for bruto in sorted((saida / "brutos").glob("*/*_r*.jsonl")):
        if "_tentativa" in bruto.stem:
            continue
        info = analisar_stream(bruto.read_text().splitlines())
        falha = motivo_de_falha(info)
        if not falha and info["resposta"]:
            continue
        condicao = bruto.parent.name
        qid, rep = bruto.stem.rsplit("_r", 1)
        print(f"descartando {qid} {condicao} r{rep}: {falha or 'sem resposta'}")
        descartar(saida, condicao, qid, int(rep))
        descartadas.add((qid, condicao, rep))

    resumo = saida / "resumo.csv"
    if resumo.exists():
        with resumo.open() as f:
            linhas = list(csv.DictReader(f))
        ficam = {}
        for l in linhas:
            chave = (l["pergunta_id"], l["condicao"], str(l["repeticao"]))
            if chave in descartadas:
                continue
            bruto = saida / "brutos" / l["condicao"] / f"{chave[0]}_r{chave[2]}.jsonl"
            if bruto.exists():
                info = analisar_stream(bruto.read_text().splitlines())
                l["recusas_ocupado"] = info["n_ocupado"]
            ficam[chave] = l
        with resumo.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CAMPOS_CSV, extrasaction="ignore")
            w.writeheader()
            for l in ficam.values():
                w.writerow({c: l.get(c, "") for c in CAMPOS_CSV})
    return len(descartadas)


def executar_com_tentativas(pergunta, condicao, rep, args, configs, saida) -> dict:
    qid = pergunta["id"]
    for t in range(1, args.tentativas + 1):
        linha = executar(pergunta, condicao, rep, args, configs, saida)
        linha["tentativa"] = t
        if linha["validacao"] != "ok":
            descartar(saida, condicao, qid, rep)
            return linha
        if consultou_o_exigido(condicao, linha):
            return linha
        if t < args.tentativas:
            for pasta, ext in (("brutos", ".jsonl"), ("respostas", ".md")):
                arq = saida / pasta / condicao / f"{qid}_r{rep}{ext}"
                arq.rename(arq.with_name(f"{qid}_r{rep}_tentativa{t}{ext}"))
            print(
                f"não consultou a fonte exigida (tentativa {t}), refazendo ...",
                end=" ",
                flush=True,
            )
    linha["validacao"] = f"NAO_CONSULTOU em {args.tentativas} tentativas"
    return linha


def checar(args, configs) -> int:
    pergunta = {
        "id": "checagem",
        "pergunta": "Chame a ferramenta guia_de_pesquisa e diga apenas o período coberto pela base.",
    }
    with tempfile.TemporaryDirectory() as tmp:
        linha = executar(pergunta, "com_aurora_sem_web", 1, args, configs, Path(tmp))
        texto = (Path(tmp) / "respostas/com_aurora_sem_web/checagem_r1.md").read_text()
    print(texto)
    ok = linha["validacao"] == "ok" and linha["chamou_guia"] == 1
    print(
        "\nCHECAGEM:",
        "OK"
        if ok
        else f"FALHOU (status_mcp={linha['status_mcp']!r}, "
        f"chamadas={linha['ferramentas']!r}, erro={linha['erro']!r})",
    )
    if not ok:
        print(
            "Se o status for needs-auth ou failed, rode `claude`, digite /mcp e "
            "autentique o servidor 'aurora' (login Google)."
        )
    return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--perguntas", help="ids separados por vírgula (padrão: todas)")
    p.add_argument(
        "--bateria",
        choices=sorted(BATERIAS),
        default="A",
        help="perguntas embutidas: A (22) ou B (17)",
    )
    p.add_argument(
        "--arquivo", help="arquivo JSON de perguntas no lugar da bateria embutida"
    )
    p.add_argument(
        "--condicoes",
        default=PADRAO_CONDICOES,
        help=f"entre {','.join(CONDICOES)} (padrão: as quatro do 2x2)",
    )
    p.add_argument("--repeticoes", type=int, default=1)
    p.add_argument(
        "--modelo", default="opus", help="apelido ou id do modelo (padrão: opus)"
    )
    p.add_argument("--esforco", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument(
        "--tentativas",
        type=int,
        default=3,
        help="nas condições com a Aurora, refaz se o modelo não a consultar",
    )
    p.add_argument(
        "--orcamento", type=float, default=5.0, help="US$ máximo por execução"
    )
    p.add_argument(
        "--tempo-limite", type=int, default=900, help="segundos por execução"
    )
    p.add_argument("--url", default=URL_PADRAO)
    p.add_argument("--saida", default=str(RAIZ / "dados" / "piloto" / "logs"))
    p.add_argument(
        "--continuar", help="pasta de uma rodada anterior: pula o que já existe"
    )
    p.add_argument(
        "--checar", action="store_true", help="só testa a conexão com a Aurora"
    )
    args = p.parse_args()

    condicoes = [c.strip() for c in args.condicoes.split(",") if c.strip()]
    for c in condicoes:
        if c not in CONDICOES:
            p.error(f"condição desconhecida: {c}")

    if args.continuar:
        saida = Path(args.continuar).resolve()
    else:
        saida = (
            Path(args.saida) / dt.datetime.now().strftime("%Y-%m-%d_%H%M")
        ).resolve()
    saida.mkdir(parents=True, exist_ok=True)
    if args.continuar:
        n = revisar_rodada(saida)
        print(f"{n} execuções descartadas para refazer.\n")
    configs = escrever_configs(saida, args.url)

    if args.checar:
        return checar(args, configs)

    meta_path = saida / "metadados.json"
    if args.continuar and meta_path.exists():
        meta = json.loads(meta_path.read_text())
        perguntas = meta["perguntas"]
        if args.arquivo:
            novas = json.loads(Path(args.arquivo).read_text())
            if [q["id"] for q in novas] != [
                q["id"] for q in perguntas
            ] and not args.perguntas:
                print(
                    f"--arquivo {args.arquivo} não é o arquivo desta rodada "
                    f"({len(perguntas)} perguntas: {perguntas[0]['id']}...). "
                    "Rode sem --arquivo para continuar a rodada."
                )
                return 2
        condicoes = meta["condicoes"]
        args.modelo = meta.get("modelo_pedido", args.modelo)
        args.esforco = meta.get("esforco", args.esforco)
        args.repeticoes = meta.get("repeticoes", args.repeticoes)
        print(
            f"Continuando a rodada: {len(perguntas)} perguntas, condições {condicoes}, modelo {args.modelo}."
        )
    else:
        conteudo = (
            Path(args.arquivo).read_text() if args.arquivo else BATERIAS[args.bateria]
        )
        perguntas = json.loads(conteudo)
    if args.perguntas:
        ids = set(args.perguntas.split(","))
        perguntas = [q for q in perguntas if q["id"] in ids]

    versao = subprocess.run(
        ["claude", "--version"], capture_output=True, text=True
    ).stdout.strip()
    if not meta_path.exists():
        conteudo_perguntas = (
            Path(args.arquivo).read_bytes()
            if args.arquivo
            else BATERIAS[args.bateria].encode()
        )
        meta_path.write_text(
            json.dumps(
                {
                    "inicio": dt.datetime.now().isoformat(timespec="seconds"),
                    "claude_code": versao,
                    "modelo_pedido": args.modelo,
                    "esforco": args.esforco,
                    "url_aurora": args.url,
                    "condicoes": condicoes,
                    "repeticoes": args.repeticoes,
                    "perguntas_sha256": hashlib.sha256(conteudo_perguntas).hexdigest(),
                    "perguntas": perguntas,
                    "prompt_extra": PROMPT_EXTRA,
                    "prompts_por_condicao": {
                        c: prompt_da_condicao(c) for c in condicoes
                    },
                    "tentativas_max": args.tentativas,
                    "comando_exemplo": {
                        c: montar_comando(
                            "<pergunta>",
                            c,
                            configs,
                            args.modelo,
                            args.orcamento,
                            args.esforco,
                        )
                        for c in condicoes
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    resumo = saida / "resumo.csv"
    novo = not resumo.exists()
    total = len(perguntas) * len(condicoes) * args.repeticoes
    feito = 0
    with resumo.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_CSV)
        if novo:
            w.writeheader()
        for rep in range(1, args.repeticoes + 1):
            for q in perguntas:
                for cond in condicoes:
                    feito += 1
                    alvo = saida / "respostas" / cond / f"{q['id']}_r{rep}.md"
                    if alvo.exists():
                        print(
                            f"[{feito}/{total}] {q['id']} {cond} r{rep}: já existe, pulando"
                        )
                        continue
                    print(
                        f"[{feito}/{total}] {q['id']} {cond} r{rep} ...",
                        end=" ",
                        flush=True,
                    )
                    linha = executar_com_tentativas(q, cond, rep, args, configs, saida)
                    if linha["validacao"].startswith(("FALHA", "INVALIDA")):
                        registro = saida / "descartados" / "resumo_descartados.csv"
                        registro.parent.mkdir(parents=True, exist_ok=True)
                        primeiro = not registro.exists()
                        with registro.open("a", newline="") as fd:
                            wd = csv.DictWriter(fd, fieldnames=CAMPOS_CSV)
                            if primeiro:
                                wd.writeheader()
                            wd.writerow(linha)
                    else:
                        w.writerow(linha)
                        f.flush()
                    print(
                        f"{linha['duracao_s']} s, {linha['n_chamadas']} chamadas, "
                        f"mcp={linha['status_mcp'] or '-'}, erro={linha['erro'] or '-'}"
                    )
                    if linha["validacao"].startswith(("FALHA", "INVALIDA")):
                        print(
                            f"\n{linha['validacao']}\n"
                            "A execução foi movida para descartados/ e a rodada para aqui. "
                            "Quando o limite renovar, retome de onde parou com:\n"
                            f"  python3 pessoal/piloto/rodar_piloto.py --continuar {saida}"
                        )
                        return 1
    print(f"\nPronto: {saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
