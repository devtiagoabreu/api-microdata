"""Rotas de clientes do ERP para o CRM (dgbcomex).

Este módulo expõe a lista de clientes do ERP (api-microdata) para que o front
dgbcomex possa selecionar e importar clientes cadastrados no ERP para o CRM.

Fonte de dados: `dbo.Clientes_Principal` no SQL Server `DBMicrodata_DGB`, lida via
`erp.query()` (somente leitura, whitelist de SELECT/WITH/EXEC).

Escopo: `faturamento:leitura` (mesmo usado pelas rotas de faturamento do CRM),
já que o campo chave no ERP é o CNPJ do cliente (`Clientes_Principal.Codigo_Cliente`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["erp"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]


def _texto(valor: Any) -> str | None:
    """Texto do ERP vem com espaço no fim (colunas char) -> strip e None quando vazio."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        return str(valor)
    limpo = valor.strip()
    return limpo or None


def _data(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    return str(valor)[:10]


def _numero(valor: Any) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


def _paginacao(total: int, pagina: int, por_pagina: int) -> dict[str, Any]:
    return {
        "total": total,
        "pagina": pagina,
        "por_pagina": por_pagina,
        "total_paginas": (total + por_pagina - 1) // por_pagina if total else 0,
    }


@router.get("/crm/clientes")
def listar_clientes(
    busca: str | None = Query(None, description="Busca por CNPJ ou razão social"),
    pagina: int = 1,
    por_pagina: int = 50,
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista de clientes do ERP, prontos para seleção no CRM.

    Filtros:
    - `busca`: pesquisa pelo CNPJ (apenas dígitos) ou pela razão social.
    - `pagina`/`por_pagina`: paginação padrão (máx. 500 por página).

    Retorna `{itens, total, pagina, por_pagina, total_paginas}`.
    """
    if pagina < 1:
        raise HTTPException(status_code=422, detail="pagina comeca em 1")
    por_pagina = max(1, min(por_pagina, 500))

    empresa_alvo = empresa_efetiva(usuario, None)

    where_conds: list[str] = []
    params: dict[str, Any] = {}

    if busca:
        # Remove pontos e barras do CNPJ para comparação com os dígitos do ERP
        cnpj_limpo = "".join(ch for ch in busca if ch.isdigit())
        where_conds.append(
            "(c.codigo_cliente LIKE :busca_cnpj OR razao_nome_cliente LIKE :busca_razao)"
        )
        params["busca_cnpj"] = f"%{cnpj_limpo}%"
        params["busca_razao"] = f"%{busca.strip()}%"

    if empresa_alvo:
        where_conds.append("empresa = :empresa")
        params["empresa"] = empresa_alvo

    where = "WHERE " + " AND ".join(where_conds) if where_conds else ""

    # Contagem total
    total_rows = erp.query(
        f"SELECT COUNT(*)::int AS total FROM dbo.Clientes_Principal {where}",
        params,
    )
    total = total_rows[0]["total"] if total_rows else 0

    # Itens da página
    offset = (pagina - 1) * por_pagina
    linhas = erp.query(
        f"""
        SELECT
            id,
            codigo_cliente,
            razao_social,
            nome_fantasia,
            cnpj,
            email,
            telefone,
            endereco,
            insc_estadual,
            UPPER(cnpj) AS cnpje
        FROM dbo.Clientes_Principal
        {where}
        ORDER BY razao_social
        OFFSET :offset ROWS
        FETCH NEXT :por_pagina ROWS ONLY
        """,
        {**params, "offset": offset, "por_pagina": por_pagina},
    )

    itens = [
        {
            "id": _texto(linha.get("id")),
            "codigo_cliente": _texto(linha.get("codigo_cliente")),
            "razao_social": _texto(linha.get("razao_social")),
            "nome_fantasia": _texto(linha.get("nome_fantasia")),
            "cnpj": _texto(linha.get("cnpj")),
            "cnpj_formatado": _formatar_cnpj(_texto(linha.get("cnpj"))),
            "email": _texto(linha.get("email")),
            "telefone": _texto(linha.get("telefone")),
            "endereco": _texto(linha.get("endereco")),
            "insc_estadual": _texto(linha.get("insc_estadual")),
        }
        for linha in linhas
    ]

    return {
        "paginacao": _paginacao(total, pagina, por_pagina),
        "itens": itens,
    }


def _formatar_cnpj(cnpj: str | None) -> str | None:
    """Formata CNPJ de '12345678000190' para '12.345.678/0001-90'."""
    if not cnpj:
        return None
    nums = "".join(ch for ch in cnpj if ch.isdigit())
    if len(nums) != 14:
        return None
    return f"{nums[:2]}.{nums[2:5]}.{nums[5:8]}/{nums[8:12]}-{nums[12:14]}"
