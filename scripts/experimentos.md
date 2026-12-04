# Experimentos

Os arquivos gerados ficam em `dados/`.

## Preparação

```
uv sync
uv run scripts/baixar_banco.py
```

Para vetorizar (só 5.2), um ambiente com torch + CUDA:

```
uv venv /tmp/gpu && uv pip install -p /tmp/gpu torch sentence-transformers numpy
```

## 5.2 Modelos de embedding

```
uv run python scripts/experimento_5_2_modelos.py corpus
/tmp/gpu/bin/python scripts/experimento_5_2_modelos.py vetorizar --todos
uv run python scripts/experimento_5_2_modelos.py avaliar --dims 512 256 --detalhe
```

## 5.3 Formas de ordenar e destaque semântico

Usa os arquivos da 5.2.

```
uv run python scripts/experimento_5_3_ordenacao.py
```

## 5.4 Custo computacional

```
uv run python scripts/experimento_5_4_latencia.py --todos --threads 2
```

## 5.5 Piloto

Precisa do Claude Code com a Aurora conectada (ver o topo do script).

```
python3 scripts/experimento_5_5_piloto.py --checar
python3 scripts/experimento_5_5_piloto.py --bateria A
python3 scripts/experimento_5_5_piloto.py --bateria B
```

Gabarito e anotação das respostas usadas no TCC: `experimento_5_5_gabarito.json` e
`experimento_5_5_anotacao.csv` (q13 com a Aurora refeita em 30/11/2026).

Os números do TCC (5.2 e 5.3) saem exatamente de arquivos de setembro de 2026
(com 237.652 ementas e 1.298 proposições votadas, mais os vetores). Rodando `corpus` com o banco publicado
hoje, o corpus muda (238.186 ementas, 1.295 votadas, rankings lexicais do FTS5
diferentes em parte das consultas), e os resultados variam um pouco. A
latência (5.4) depende da máquina.
