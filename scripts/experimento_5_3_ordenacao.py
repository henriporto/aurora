"""
Esse arquivo é referente ao experimento que compara três formas de ordenar
as ementas (só densa, híbrida com AND completado por OR e híbrida só com AND) e
verifica se o destaque semântico separa resultados certos de errados (seção 5.3
do TCC, "Formas de ordenar e o destaque semântico").

Usa os arquivos gerados pelo experimento da seção 5.2 (passos `corpus` e
`vetorizar`). A partir da pasta leis-mcp:

    uv run python scripts/experimento_5_3_ordenacao.py              # Qwen3
    uv run python scripts/experimento_5_3_ordenacao.py --modelos minilm qwen3-0.6b

A primeira parte imprime MRR@10 e hit@10 de cada forma, para paráfrases e
exatas, nos universos "votadas" e "todas". A segunda imprime o destaque
semântico (Equação do destaque, seção 4.4): do primeiro resultado nas consultas
fora do acervo e da matéria central nas paráfrases.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from experimento_5_2_modelos import (
    ABSURDAS,
    CONSULTAS,
    SAIDA_PADRAO,
    Avaliacao,
    carregar_vetores,
    destaque,
)

FORMAS = ("densa", "AND+OR", "AND")


def ordenacao(av: Avaliacao, saida: Path, modelos: list[str]) -> None:
    print("Formas de ordenar — células MRR@10/hit@10")
    for nome in modelos:
        E, Q = carregar_vetores(saida, nome)
        for conjunto in av.conjuntos:
            print(f"\n{nome}, {conjunto}")
            print(f"{'forma':10}{'votadas':>14}{'todas':>14}")
            for forma in FORMAS:
                cel = [
                    av.metricas(E, Q, conjunto, forma, u) for u in ("votadas", "todas")
                ]
                print(f"{forma:10}" + "".join(f"{m:>9.3f}/{h:.2f}" for m, h in cel))


def tabela_destaque(av: Avaliacao, saida: Path, nome: str) -> None:
    E, Q = carregar_vetores(saida, nome)
    n_c = len(CONSULTAS)
    print(f"\nDestaque semântico ({nome}), sobre o acervo inteiro")
    for j, q in enumerate(ABSURDAS):
        s = E @ Q[n_c + j]
        print(f"  1º resultado de {q!r}: {destaque(s, s.max()):.2f}")
    centrais = []
    for qi, q, _ in av.conjuntos["PARÁFRASES"]:
        s = E @ Q[qi]
        rel = av.relevantes[q]
        if rel.any():
            centrais.append(destaque(s, s[rel].max()))
    p10, p25, p50 = np.percentile(centrais, [10, 25, 50])
    print(
        f"  matéria central das paráfrases: p10 {p10:.2f}, p25 {p25:.2f}, p50 {p50:.2f}"
    )
    absurda = max(destaque(E @ Q[n_c + j], (E @ Q[n_c + j]).max()) for j in range(2))
    abaixo = sum(c <= absurda for c in centrais)
    print(
        f"  matérias centrais com destaque <= ao da consulta sem sentido mais destacada: {abaixo} de {len(centrais)}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--saida", default=str(SAIDA_PADRAO))
    ap.add_argument("--modelos", nargs="+", default=["qwen3-0.6b"])
    ap.add_argument(
        "--destaque", default="qwen3-0.6b", help="modelo da tabela de destaque"
    )
    args = ap.parse_args()
    saida = Path(args.saida)
    av = Avaliacao(saida)
    ordenacao(av, saida, args.modelos)
    tabela_destaque(av, saida, args.destaque)


if __name__ == "__main__":
    main()
