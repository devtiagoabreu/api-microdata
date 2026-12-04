"""Representantes (vendedores) do ERP para importacao no CRM (dgbcomex).

Fonte: `dbo.Rec_Vendedores` (PK `Codigo_Vendedores`). Somente leitura via
`erp.query()`; escopo `faturamento:leitura`.

O retorno inclui os campos usados pelo importador generico do dgbcomex
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`, `uf`,
`ativo`) e campos extras para exibicao.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["erp"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        valor = str(valor)
    limpo = valor.strip()
    return limpo or None


def _telefone(ddd: Any, fone: Any) -> str | None:
    partes = [p for p in (_texto(ddd), _texto(fone)) if p]
    return " ".join(partes) or None


def _booleano_sn(valor: Any) -> bool:
    return (_texto(valor) or "").upper() == "S"


def _paginacao(total: int, pagina: int, por_pagina: int) -> dict[str, Any]:
    return {
        "total": total,
        "pagina": pagina,
        "por_pagina": por_pagina,
        "total_paginas": (total + por_pagina - 1) // por_pagina if total else 0,
    }


def _filtros(busca: str | None) -> tuple[str, list[Any]]:
    condicoes = ["1 = 1"]
    params: list[Any] = []
    if busca:
        termo = busca.strip()
        condicoes.append(
            "(Codigo_Vendedores like ? or Nome_Vendedores like ? "
            "or CGC_Vendedores like ? or Cidade_Vendedores like ?)"
        )
        params.extend([f"%{termo}%", f"%{termo}%", f"%{termo}%", f"%{termo}%"])
    return " and ".join(condicoes), params


@router.get("/crm/representantes")
def listar_representantes(
    busca: str | None = Query(None, description="Busca por codigo, nome, CNPJ ou cidade"),
    pagina: int = 1,
    por_pagina: int = 50,
    usuario: _faturamento = None,
) -> dict[str, Any]:
    if pagina < 1:
        raise HTTPException(status_code=422, detail="pagina comeca em 1")
    por_pagina = max(1, min(por_pagina, 2000))

    where, params = _filtros(busca)

    total_linhas = erp.query(
        f"select count(*) as total from dbo.Rec_Vendedores where {where}",
        tuple(params),
    )
    total = int(total_linhas[0]["total"] or 0) if total_linhas else 0

    offset = (pagina - 1) * por_pagina
    linhas = erp.query(
        f"""
        select
            Codigo_Vendedores as codigo,
            Nome_Vendedores as nome,
            CGC_Vendedores as cgc,
            Email_Vendedores as email,
            DDD1_Vendedores as ddd1,
            Fone1_Vendedores as fone1,
            Endereco_Vendedores as endereco,
            Cidade_Vendedores as cidade,
            UF_Vendedores as uf,
            Ativo as ativo,
            Gerente as gerente,
            Diretor as diretor
        from dbo.Rec_Vendedores
        where {where}
        order by Nome_Vendedores
        offset {offset} rows fetch next {por_pagina} rows only
        """,
        tuple(params),
    )

    itens = []
    for linha in linhas:
        codigo = _texto(linha.get("codigo"))
        nome = _texto(linha.get("nome"))
        cnpj = _texto(linha.get("cgc")) or codigo
        cargo = "Gerente" if _booleano_sn(linha.get("gerente")) else None
        if not cargo and _booleano_sn(linha.get("diretor")):
            cargo = "Diretor"
        itens.append(
            {
                "id": codigo,
                "codigo": codigo,
                "nome": nome,
                "razao_social": nome,
                "cnpj": cnpj,
                "cnpj_cpf": cnpj,
                "email": _texto(linha.get("email")),
                "telefone": _telefone(linha.get("ddd1"), linha.get("fone1")),
                "endereco": _texto(linha.get("endereco")),
                "cidade": _texto(linha.get("cidade")),
                "uf": _texto(linha.get("uf")),
                "ativo": _booleano_sn(linha.get("ativo")),
                "cargo": cargo,
            }
        )

    return {"paginacao": _paginacao(total, pagina, por_pagina), "itens": itens}
