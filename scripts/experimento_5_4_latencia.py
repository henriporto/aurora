"""
Este arquivo é referente ao experimento que mede a latência de vetorizar
uma consulta em CPU com cada modelo, como o servidor faz a cada termo de busca
(seção 5.4 do TCC, "Custo computacional").

Não precisa de GPU nem dos vetores do corpus: baixa cada modelo do Hugging Face
e codifica cinco consultas repetidas, depois de uma de aquecimento. O padrão de
2 threads imita as 2 vCPU da máquina de produção. A partir da pasta leis-mcp:

    uv run python scripts/experimento_5_4_latencia.py --todos
    uv run python scripts/experimento_5_4_latencia.py qwen3-0.6b e5-large --threads 2

Mede com time.perf_counter: no WSL, time.time saltou numa rodada e produziu
latências negativas.
"""

from __future__ import annotations

import argparse
import sys
import time

from experimento_5_2_modelos import MODELOS

CONSULTAS = [
    "reforma tributária",
    "apostas esportivas online",
    "marco temporal para demarcação de terras indígenas",
    "piso salarial da enfermagem",
    "regulação da inteligência artificial",
]


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("modelos", nargs="*", choices=sorted(MODELOS))
    ap.add_argument("--todos", action="store_true")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--repeticoes", type=int, default=4)
    args = ap.parse_args()
    nomes = list(MODELOS) if args.todos else args.modelos
    if not nomes:
        sys.exit("Informe os modelos ou use --todos.")

    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(args.threads)
    for nome in nomes:
        repo, pref_q, _ = MODELOS[nome]
        modelo = SentenceTransformer(repo, device="cpu")
        modelo.encode(pref_q + "aquecimento")
        consultas = CONSULTAS * args.repeticoes
        inicio = time.perf_counter()
        for c in consultas:
            modelo.encode(pref_q + c)
        ms = 1000 * (time.perf_counter() - inicio) / len(consultas)
        print(
            f"{nome:20} {ms:6.0f} ms/consulta ({args.threads} threads de CPU)",
            flush=True,
        )
        del modelo


if __name__ == "__main__":
    main()
