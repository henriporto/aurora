"""
Log do processo.

Tudo vai para stderr: no transporte stdio, o stdout é o canal do protocolo MCP.
Por isso nenhum módulo deste pacote usa `print`.
"""

from __future__ import annotations

import logging
import sys


class _SemDadosDaChamada(logging.Filter):
    """Tira do log o que pode conter dados do usuário ou segredos.

    - erros de ferramenta do FastMCP: a pilha e a mensagem da exceção podem
      repetir os argumentos; fica só o tipo da exceção (o detalhe vai para o
      banco de usuários, apagado no prazo de retenção);
    - log de acesso do uvicorn: a query string do retorno do OAuth leva o
      código de autorização; fica só o caminho.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            args = list(record.args)
            if len(args) >= 3 and isinstance(args[2], str):
                args[2] = args[2].split("?", 1)[0]
                record.args = tuple(args)
        elif record.exc_info and record.exc_info[0] is not None:
            tipo = record.exc_info[0].__name__
            record.msg = f"{record.getMessage()} ({tipo}; detalhes omitidos do log)"
            record.args = None
            record.exc_info = None
            record.exc_text = None
        return True


def configurar_log(nivel: str = "INFO") -> None:
    raiz = logging.getLogger()
    if any(getattr(h, "_leis", False) for h in raiz.handlers):
        return
    manipulador = logging.StreamHandler(sys.stderr)
    manipulador._leis = True  # type: ignore[attr-defined]
    manipulador.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    raiz.addHandler(manipulador)
    raiz.setLevel(nivel)
    # Bibliotecas ruidosas: o que interessa delas são avisos e erros. O httpx2
    # (cliente HTTP do arcabouço MCP) registra em INFO a URL da validação do
    # Google, que leva o access_token do usuário: não pode ficar em INFO.
    for ruidoso in (
        "httpx",
        "httpx2",
        "httpcore",
        "sentence_transformers",
        "urllib3",
        "filelock",
    ):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    # Filtros de logger valem com qualquer manipulador (FastMCP e uvicorn têm os seus).
    filtro = _SemDadosDaChamada()
    for nome in ("fastmcp.server.server", "uvicorn.access"):
        logging.getLogger(nome).addFilter(filtro)
