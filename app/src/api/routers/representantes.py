"""Rotas de representantes do ERP para o CRM (dgbcomex).

Este módulo expõe a lista de representantes (vendedores/consultores) do ERP
para que o front dgbcomex possa selecionar e importar representantes
cadastrados no ERP para o CRM.

Fonte de dados: `dbo.Representantes` no SQL Server `DBMicrodata_DGB`, lida via
`erp.query()` (somente leitura, whitelist de SELECT/WITH/EXEC).

Escopo: `faturamento:leitura` (mesmo usado pelas rotas de faturamento do CRM).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["erp"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return str(valor)
    limpo = valor.strip()
    return limpo or None


@router.get("/crm/representantes")
def listar_representantes(
    busca: str | None = Query(None, description="Busca por nome do representante"),
    pagina: int = 1,
    por_pagina: int = 50,
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista de representantes do ERP, prontos para seleção no CRM.

    Filtros:
    - `busca`: pesquisa pelo nome do representante.
    - `pagina`/`por_pagina`: paginação padrão (máx. 500 por página).

    Retorna `{itens, total, pagina, por_pagina, total_paginas}`.
    """
    if pagina < 1:
        raise HTTPException(status_code=422, detail="pagina comeca em 1")
    por_pagina = max(1, min(por_pagina, 500))

    where: str = ""
    params: dict[str, Any] = {}

    if busca:
        where = "WHERE nome LIKE :busca"
        params["busca"] = f"%{busca.strip()}%"

    # Contagem total
    total_rows = erp.query(
        f"SELECT COUNT(*)::int AS total FROM dbo.Representantes {where}",
        params,
    )
    total = total_rows[0]["total"] if total_rows else 0

    # Itens da página
    offset = (pagina - 1) * por_pagina
    linhas = erp.query(
        f"""
        SELECT
            id,
            nome,
            email,
            telefone,
            cargo
        FROM dbo.Representantes
        {where}
        ORDER BY nome
        OFFSET :offset ROWS
        FETCH NEXT :por_pagina ROWS ONLY
        """,
        {**params, "offset": offset, "por_pagina": por_pagina},
    )

    itens = [
        {
            "id": _texto(linha.get("id")),
            "nome": _texto(linha.get("nome")),
            "email": _texto(linha.get("email")),
            "telefone": _texto(linha.get("telefone")),
            "cargo": _texto(linha.get("cargo")),
        }
        for linha in linhas
    ]

    return {
        "paginacao": {
            "total": total,
            "pagina": pagina,
            "por_pagina": por_pagina,
            "total_paginas": (total + por_pagina - 1) // por_pagina if total else 0,
        },
        "itens": itens,
    }
