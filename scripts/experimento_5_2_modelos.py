"""
Experimento que compara oito modelos de embedding na busca densa das ementas, inclusive
com vetores truncados em 512 e 256 dimensões (seção 5.2 do TCC, "Modelos de embedding")

Também guarda o que os experimentos das seções 5.3 e 5.4 reutilizam: as
consultas e o gabarito, os modelos avaliados e a exportação do corpus

Passos, a partir da pasta leis-mcp (comandos completos em scripts/experimentos.md):

    uv run python scripts/experimento_5_2_modelos.py corpus
    <python com torch+CUDA> scripts/experimento_5_2_modelos.py vetorizar --todos
    uv run python scripts/experimento_5_2_modelos.py avaliar [--dims 512 256] [--detalhe]

`corpus` lê o banco (dados/leis.db) e grava dados/avaliacao_embeddings/corpus.json
com as ementas com ano, os IDs com votação nominal e os rankings lexicais do
FTS5 de cada consulta, calculados pelo próprio Buscador do servidor.
`vetorizar` gera os vetores do corpus e das consultas na GPU, um modelo por vez.
`avaliar` imprime MRR@10 e hit@10 da busca densa para paráfrases e exatas, nos
universos "votadas" (proposições com votação nominal) e "todas".

Gabarito: a matéria central de cada tema, identificada por "SIGLA NÚMERO ANO";
todos os registros com essa identificação (Câmara e Senado) contam como relevantes.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parents[1]
SAIDA_PADRAO = RAIZ / "dados" / "avaliacao_embeddings"
BANCO_PADRAO = RAIZ / "dados" / "leis.db"


CONSULTAS = [
    (
        "reforma tributária",
        ["PEC 45 2019", "PEC 110 2019", "PLP 68 2024", "PEC 293 2004"],
    ),
    ("regulamentação do IVA dual, IBS e CBS", ["PLP 68 2024"]),
    ("apostas esportivas online", ["PL 3626 2023", "MPV 1182 2023"]),
    ("bets", ["PL 3626 2023", "MPV 1182 2023"]),
    (
        "marco temporal para demarcação de terras indígenas",
        ["PL 490 2007", "PL 2903 2023", "PEC 48 2023"],
    ),
    ("privatização da Eletrobras", ["MPV 1031 2021"]),
    ("regulação da inteligência artificial", ["PL 2338 2023", "PL 21 2020"]),
    ("combate às fake news e regulação das plataformas digitais", ["PL 2630 2020"]),
    ("novo arcabouço fiscal que substitui o teto de gastos", ["PLP 93 2023"]),
    ("autonomia do Banco Central", ["PLP 19 2019", "PLP 112 2019"]),
    ("reforma da previdência", ["PEC 6 2019"]),
    ("novo marco legal do saneamento", ["PL 4162 2019"]),
    ("flexibilização do licenciamento ambiental", ["PL 2159 2021"]),
    ("posse e porte de armas para colecionadores e atiradores", ["PL 3723 2019"]),
    ("piso salarial da enfermagem", ["PL 2564 2020", "PEC 11 2022"]),
    ("PEC dos precatórios", ["PEC 23 2021"]),
    (
        "desoneração da folha de pagamento dos setores que mais empregam",
        ["PL 334 2023"],
    ),
    ("educação domiciliar homeschooling", ["PL 3179 2012"]),
    ("voto impresso auditável", ["PEC 135 2019"]),
    ("prerrogativas e imunidade parlamentar", ["PEC 3 2021"]),
    ("energia solar e geração distribuída", ["PL 5829 2019"]),
    ("renegociação das dívidas dos estados com a União", ["PLP 121 2024"]),
    ("taxação de fundos exclusivos e offshores", ["PL 4173 2023"]),
    ("fim da saidinha temporária de presos", ["PL 2253 2022"]),
    ("proibição de celular nas escolas", ["PL 4932 2024"]),
    ("teto do ICMS sobre combustíveis e energia", ["PLP 18 2022"]),
    ("isenção do imposto de renda para quem ganha até 5 mil reais", ["PL 1087 2025"]),
    ("reforma administrativa do serviço público", ["PEC 32 2020"]),
    ("novo ensino médio", ["PL 5230 2023"]),
    ("flexibilização do registro de agrotóxicos", ["PL 6299 2002", "PL 1459 2022"]),
    ("aborto após 22 semanas equiparado a homicídio", ["PL 1904 2024"]),
    ("cotas raciais em concursos públicos", ["PL 1958 2021"]),
    (
        "anistia a partidos que descumpriram cotas de candidaturas femininas e de negros",
        ["PEC 9 2023"],
    ),
    ("limitar decisões monocráticas do STF", ["PEC 8 2021"]),
    ("cigarros eletrônicos vapes", ["PL 5008 2023"]),
    ("marco legal dos games e jogos eletrônicos", ["PL 2796 2021"]),
    ("parcelamento de dívidas previdenciárias dos municípios", ["PEC 66 2023"]),
]
ABSURDAS = [
    "qwertyuiop",
    "asdf ghjk lkjh",
    "receita de bolo de chocolate",
    "escalação do time de futebol",
]

EXATAS = [
    ("Programa MOVER", ["MPV 1205 2023"]),
    ("Política Nacional Aldir Blanc", ["MPV 1274 2024"]),
    ("Desenrola", ["MPV 1176 2023"]),
    ("Propag", ["PLP 121 2024"]),
    ("Perse", ["MPV 1147 2022"]),
    ("Acredita no Primeiro Passo", ["MPV 1213 2024"]),
    ("Eletrobras", ["MPV 1031 2021"]),
    ("apostas de quota fixa", ["PL 3626 2023"]),
    ("Sistema Tributário Nacional", ["PEC 45 2019"]),
    ("marco temporal", ["PEC 48 2023", "PL 2903 2023", "PL 490 2007"]),
]


TODAS_AS_CONSULTAS = [c for c, _ in CONSULTAS] + ABSURDAS + [c for c, _ in EXATAS]


INSTRUCAO = (
    "Instruct: Given a topic of Brazilian legislation, retrieve summaries (ementas) "
    "of bills that deal with this topic\nQuery: "
)

MODELOS: dict[str, tuple[str, str, str]] = {
    "minilm": ("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", "", ""),
    "e5-small": ("intfloat/multilingual-e5-small", "query: ", "passage: "),
    "e5-base": ("intfloat/multilingual-e5-base", "query: ", "passage: "),
    "e5-large": ("intfloat/multilingual-e5-large", "query: ", "passage: "),
    "e5-large-instruct": ("intfloat/multilingual-e5-large-instruct", INSTRUCAO, ""),
    "bge-m3": ("BAAI/bge-m3", "", ""),
    "arctic-l-v2": ("Snowflake/snowflake-arctic-embed-l-v2.0", "query: ", ""),
    "qwen3-0.6b": ("Qwen/Qwen3-Embedding-0.6B", INSTRUCAO, ""),
}

K_RRF = 60
TETO_DENSO = 2000
BLOCO = 20_000


class Avaliacao:
    def __init__(self, saida: Path) -> None:
        arquivo = saida / "corpus.json"
        if not arquivo.exists():
            sys.exit(f"{arquivo} não existe; rode antes o passo `corpus`.")
        corpus = json.loads(arquivo.read_text())
        self.ids: list[int] = corpus["ids"]
        self.chave = np.array(corpus["chave"])
        self.lex: dict = corpus["lex"]
        self.posicao = {pid: i for i, pid in enumerate(self.ids)}
        votados = set(corpus["votados"])
        self.universos = {
            "votadas": np.array([i in votados for i in self.ids]),
            "todas": np.ones(len(self.ids), bool),
        }
        n_c, n_a = len(CONSULTAS), len(ABSURDAS)
        self.conjuntos = {
            "PARÁFRASES": [(i, q, alvos) for i, (q, alvos) in enumerate(CONSULTAS)],
            "EXATAS": [
                (n_c + n_a + i, q, alvos) for i, (q, alvos) in enumerate(EXATAS)
            ],
        }
        self.relevantes = {
            q: np.isin(self.chave, alvos)
            for itens in self.conjuntos.values()
            for _, q, alvos in itens
        }

    @staticmethod
    def ordenar(scores: np.ndarray, universo: np.ndarray) -> np.ndarray:
        idx = np.nonzero(universo)[0]
        return idx[np.argsort(-scores[idx], kind="stable")]

    def ranking(
        self, s: np.ndarray, consulta: str, forma: str, universo: str
    ) -> np.ndarray:
        u = self.universos[universo]
        densa = self.ordenar(s, u)
        if forma == "densa":
            return densa
        sc = np.zeros(len(self.ids))
        for r, i in enumerate(densa[:TETO_DENSO], 1):
            sc[i] += 1 / (K_RRF + r)
        lexicais = self.lex[f"{forma} {universo}"][consulta]
        lex = [
            self.posicao[p]
            for p in lexicais
            if p in self.posicao and u[self.posicao[p]]
        ]
        for r, i in enumerate(lex, 1):
            sc[i] += 1 / (K_RRF + r)
        return self.ordenar(sc, u)

    def metricas(
        self, E: np.ndarray, Q: np.ndarray, conjunto: str, forma: str, universo: str
    ) -> tuple[float, float]:
        mrr = hit = n = 0
        for qi, q, _ in self.conjuntos[conjunto]:
            rel = self.relevantes[q] & self.universos[universo]
            if not rel.any():
                continue
            n += 1
            achados = np.nonzero(rel[self.ranking(E @ Q[qi], q, forma, universo)])[0]
            r = achados[0] + 1 if len(achados) else 10**9
            mrr += 1 / r if r <= 10 else 0
            hit += r <= 10
        return mrr / n, hit / n


def destaque(s: np.ndarray, valor: float) -> float:
    mediana = np.median(s)
    return float((valor - mediana) / (np.percentile(s, 99) - mediana + 1e-9))


def carregar_vetores(
    saida: Path, nome: str, dim: int | None = None
) -> tuple[np.ndarray, np.ndarray]:
    arquivo = saida / f"emb_{nome}.npz"
    if not arquivo.exists():
        sys.exit(f"{arquivo} não existe; rode antes o passo `vetorizar {nome}`.")
    z = np.load(arquivo)
    E, Q = z["E"].astype(np.float32), z["Q"].astype(np.float32)
    if dim:
        E = E[:, :dim] / np.linalg.norm(E[:, :dim], axis=1, keepdims=True)
        Q = Q[:, :dim] / np.linalg.norm(Q[:, :dim], axis=1, keepdims=True)
    return E, Q


def modelos_disponiveis(saida: Path) -> list[str]:
    return [m for m in MODELOS if (saida / f"emb_{m}.npz").exists()]


def passo_corpus(args: argparse.Namespace) -> None:
    import os

    banco = Path(args.banco).resolve()
    if not banco.exists():
        sys.exit(f"Banco não encontrado em {banco}; baixe com scripts/baixar_banco.py.")
    os.environ.setdefault("LEIS_DB_PATH", str(banco))
    sys.path.insert(0, str(RAIZ / "src"))
    from leis_mcp.dados.buscador import Buscador
    from leis_mcp.texto import ementa_sem_profissoes

    conn = sqlite3.connect(f"file:{banco}?mode=ro", uri=True)
    votados = sorted(
        r[0] for r in conn.execute("SELECT DISTINCT id_proposicao FROM votacoes WHERE tem_voto_nominal = 1")
    )
    linhas = conn.execute(
        "SELECT id_proposicao, sigla_tipo, numero, ano, ementa FROM proposicoes "
        "WHERE ano > 0 AND ementa IS NOT NULL AND TRIM(ementa) <> '' ORDER BY id_proposicao"
    ).fetchall()

    buscador = Buscador()
    lexical: dict[str, dict[str, list[int]]] = {}
    for universo, lista in (("todas", None), ("votadas", votados)):
        for variante, com_or in (("AND+OR", True), ("AND", False)):
            lexical[f"{variante} {universo}"] = {
                q: [
                    r["id_proposicao"]
                    for r in buscador.buscar_fts_ementas(
                        q, lista, completar_com_or=com_or
                    )
                ]
                for q in TODAS_AS_CONSULTAS
            }
    corpus = {
        "ids": [r[0] for r in linhas],
        "chave": [f"{r[1]} {r[2]} {r[3]}" for r in linhas],
        "txt": [ementa_sem_profissoes(r[4]) for r in linhas],
        "votados": votados,
        "lex": lexical,
    }
    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)
    (saida / "corpus.json").write_text(json.dumps(corpus, ensure_ascii=False))
    print(
        f"{len(linhas)} ementas, {len(votados)} proposições votadas -> {saida / 'corpus.json'}"
    )


def passo_vetorizar(args: argparse.Namespace) -> None:
    import torch
    from sentence_transformers import SentenceTransformer

    saida = Path(args.saida)
    corpus = json.loads((saida / "corpus.json").read_text())
    textos = corpus["txt"]
    del corpus
    nomes = list(MODELOS) if args.todos else args.modelos
    if not nomes:
        sys.exit("Informe os modelos ou use --todos.")
    for nome in nomes:
        repo, pref_q, pref_d = MODELOS[nome]
        destino = saida / f"emb_{nome}.npz"
        if destino.exists():
            print(f"{nome}: já existe, pulando")
            continue
        inicio = time.perf_counter()
        modelo = SentenceTransformer(
            repo, device="cuda", model_kwargs={"torch_dtype": torch.float16}
        )
        modelo.max_seq_length = args.max_tokens
        partes = []
        for i in range(0, len(textos), BLOCO):
            partes.append(
                modelo.encode(
                    [pref_d + t for t in textos[i : i + BLOCO]],
                    batch_size=args.lote,
                    normalize_embeddings=True,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                ).astype(np.float16)
            )
            torch.cuda.empty_cache()
        E = np.vstack(partes)
        tempo = time.perf_counter() - inicio
        Q = modelo.encode(
            [pref_q + c for c in TODAS_AS_CONSULTAS],
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        np.savez(destino, E=E, Q=Q.astype(np.float32), tempo=tempo)
        print(
            f"{nome}: dim {E.shape[1]}, corpus em {tempo:.0f} s -> {destino}",
            flush=True,
        )
        del modelo, partes, E
        torch.cuda.empty_cache()


def passo_avaliar(args: argparse.Namespace) -> None:
    saida = Path(args.saida)
    av = Avaliacao(saida)
    nomes = modelos_disponiveis(saida)
    if not nomes:
        sys.exit("Nenhum vetor encontrado; rode antes o passo `vetorizar`.")
    variantes = [(n, None) for n in nomes] + [(n, d) for n in nomes for d in args.dims]
    print("Busca densa — células MRR@10/hit@10")
    for conjunto in av.conjuntos:
        print(f"\n{conjunto}")
        print(f"{'modelo':22}{'votadas':>14}{'todas':>14}")
        for nome, dim in variantes:
            E, Q = carregar_vetores(saida, nome)
            if dim:
                if dim >= E.shape[1]:
                    continue
                E, Q = carregar_vetores(saida, nome, dim)
            rotulo = f"{nome}@{dim}" if dim else nome
            cel = [
                av.metricas(E, Q, conjunto, "densa", u) for u in ("votadas", "todas")
            ]
            print(f"{rotulo:22}" + "".join(f"{m:>9.3f}/{h:.2f}" for m, h in cel))

    if args.detalhe:
        print("\nPosição do 1º relevante (PARÁFRASES, densa, acervo inteiro):")
        posicoes = {}
        for nome in nomes:
            E, Q = carregar_vetores(saida, nome)
            pos = []
            for qi, q, _ in av.conjuntos["PARÁFRASES"]:
                achados = np.nonzero(
                    av.relevantes[q][av.ordenar(E @ Q[qi], av.universos["todas"])]
                )[0]
                pos.append(int(achados[0]) + 1 if len(achados) else -1)
            posicoes[nome] = pos
        print(" " * 50 + "".join(f"{n[:10]:>11}" for n in nomes))
        for i, (consulta, _) in enumerate(CONSULTAS):
            print(
                f"{consulta[:48]:50}" + "".join(f"{posicoes[n][i]:>11}" for n in nomes)
            )


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--saida", default=str(SAIDA_PADRAO), help="pasta dos arquivos do experimento"
    )
    sub = ap.add_subparsers(dest="passo", required=True)
    c = sub.add_parser("corpus", help="exporta ementas e rankings lexicais do banco")
    c.add_argument("--banco", default=str(BANCO_PADRAO))
    v = sub.add_parser("vetorizar", help="gera os vetores na GPU")
    v.add_argument("modelos", nargs="*", choices=sorted(MODELOS))
    v.add_argument("--todos", action="store_true")
    v.add_argument("--max-tokens", type=int, default=256)
    v.add_argument("--lote", type=int, default=64)
    a = sub.add_parser("avaliar", help="MRR@10 e hit@10 da busca densa")
    a.add_argument(
        "--dims",
        type=int,
        nargs="*",
        default=[],
        help="avalia também vetores truncados",
    )
    a.add_argument(
        "--detalhe", action="store_true", help="posição do 1º relevante por consulta"
    )
    args = ap.parse_args()
    {"corpus": passo_corpus, "vetorizar": passo_vetorizar, "avaliar": passo_avaliar}[
        args.passo
    ](args)


if __name__ == "__main__":
    main()
