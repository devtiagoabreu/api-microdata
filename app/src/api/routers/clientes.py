"""Clientes do ERP para importacao no CRM (dgbcomex).

Fonte: `dbo.Clientes_Principal` (cliente e fornecedor na mesma tabela).
Somente leitura via `erp.query()`; escopo `faturamento:leitura`.

O retorno ja inclui os campos que o importador generico do dgbcomex usa
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`, `uf`)
e campos extras para exibicao, incluindo `ultimo_faturamento` e
`produtos_ultimo_faturamento` (ultima nota faturada do cliente).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["erp"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]

TIPO_CLIENTE = "c.Tipo_Entidade in ('C', 'A')"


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


def _booleano_sn(valor: Any) -> bool | None:
    texto = _texto(valor)
    if texto is None:
        return None
    return texto.upper() == "S"


def _paginacao(total: int, pagina: int, por_pagina: int) -> dict[str, Any]:
    return {
        "total": total,
        "pagina": pagina,
        "por_pagina": por_pagina,
        "total_paginas": (total + por_pagina - 1) // por_pagina if total else 0,
    }


def _filtros(busca: str | None) -> tuple[str, list[Any]]:
    condicoes = [TIPO_CLIENTE]
    params: list[Any] = []
    if busca:
        termo = busca.strip()
        digitos = "".join(ch for ch in termo if ch.isdigit())
        condicoes.append(
            "(c.CGC_Cliente like ? or c.Codigo_Cliente like ? "
            "or c.Razao_Nome_Cliente like ? or c.Cidade_Cliente like ?)"
        )
        params.extend([f"%{digitos or termo}%", f"%{digitos or termo}%", f"%{termo}%", f"%{termo}%"])
    return " and ".join(condicoes), params


@router.get("/crm/clientes")
def listar_clientes(
    busca: str | None = Query(None, description="Busca por CNPJ, codigo, razao social ou cidade"),
    pagina: int = 1,
    por_pagina: int = 0,
    usuario: _faturamento = None,
) -> dict[str, Any]:
    if pagina < 1:
        raise HTTPException(status_code=422, detail="pagina comeca em 1")
    # por_pagina = 0 significa "sem limite" (traz todos os registros)
    if por_pagina < 0:
        por_pagina = 0
    if por_pagina > 0:
        por_pagina = max(1, min(por_pagina, 10000))

    where, params = _filtros(busca)

    total_linhas = erp.query(
        f"select count(*) as total from dbo.Clientes_Principal c where {where}",
        tuple(params),
    )
    total = int(total_linhas[0]["total"] or 0) if total_linhas else 0

    # Query com ultimo faturamento e produtos da ultima nota por cliente
    paginacao_sql = ""
    query_params = list(params)
    if por_pagina > 0:
        offset = (pagina - 1) * por_pagina
        paginacao_sql = "offset ? rows fetch next ? rows only"
        query_params.extend([offset, por_pagina])

    linhas = erp.query(
        f"""
        with UltimoFatPorCliente as (
            select
                p.Cliente as codigo_cliente,
                convert(char(10), p.Data_Emissao, 120) as ultimo_faturamento,
                p.Nr_Nota as ultimo_nr_nota,
                p.Empresa as ultimo_empresa,
                row_number() over (
                    partition by p.Cliente
                    order by convert(char(10), p.Data_Emissao, 120) desc, p.Nr_Nota desc
                ) as rn
            from dbo.Fat_Pedido p
        ),
        UltimoFat as (
            select codigo_cliente, ultimo_faturamento, ultimo_nr_nota, ultimo_empresa
            from UltimoFatPorCliente
            where rn = 1
        ),
        ProdutosPorNota as (
            select
                i.Empresa, i.Nr_Nota,
                stuff((
                    select ', ' + i2.Cod_Produto + '-' + i2.Des_Produto
                    from dbo.Fat_Itens_Pedido i2
                    where i2.Empresa = i.Empresa and i2.Nr_Nota = i.Nr_Nota
                    for xml path(''), type
                ).value('.', 'nvarchar(max)'), 1, 2, '') as produtos
            from dbo.Fat_Itens_Pedido i
            group by i.Empresa, i.Nr_Nota
        )
        select
            c.Codigo_Cliente as codigo_cliente,
            c.Razao_Nome_Cliente as razao_social,
            c.CGC_Cliente as cgc,
            c.EMail_Cliente as email,
            c.DDD1_Cliente as ddd1,
            c.Fone1_Cliente as fone1,
            c.Endereco_Cliente as endereco,
            c.Cidade_Cliente as cidade,
            c.Estado_Cliente as uf,
            c.Insc_Estadual as insc_estadual,
            c.Tipo_Entidade as tipo_entidade,
            c.Inativo as inativo,
            c.Cliente_Bloqueado as bloqueado,
            uf.ultimo_faturamento,
            ppn.produtos as produtos_ultimo_faturamento
        from dbo.Clientes_Principal c
        left join UltimoFat uf on uf.codigo_cliente = c.Codigo_Cliente
        left join ProdutosPorNota ppn
            on ppn.Empresa = uf.ultimo_empresa
           and ppn.Nr_Nota = uf.ultimo_nr_nota
        where {where}
        order by c.Razao_Nome_Cliente
        {paginacao_sql}
        """,
        tuple(query_params),
    )

    itens = []
    for linha in linhas:
        codigo = _texto(linha.get("codigo_cliente"))
        razao = _texto(linha.get("razao_social"))
        cnpj = _texto(linha.get("cgc")) or codigo
        itens.append(
            {
                "id": codigo,
                "codigo_cliente": codigo,
                "nome": razao,
                "razao_social": razao,
                "cnpj": cnpj,
                "cnpj_cpf": cnpj,
                "email": _texto(linha.get("email")),
                "telefone": _telefone(linha.get("ddd1"), linha.get("fone1")),
                "endereco": _texto(linha.get("endereco")),
                "cidade": _texto(linha.get("cidade")),
                "uf": _texto(linha.get("uf")),
                "insc_estadual": _texto(linha.get("insc_estadual")),
                "tipo_entidade": _texto(linha.get("tipo_entidade")),
                "inativo": _booleano_sn(linha.get("inativo")),
                "bloqueado": _booleano_sn(linha.get("bloqueado")),
                "ultimo_faturamento": _texto(linha.get("ultimo_faturamento")),
                "produtos_ultimo_faturamento": _texto(linha.get("produtos_ultimo_faturamento")),
            }
        )

    return {"paginacao": _paginacao(total, pagina, por_pagina if por_pagina > 0 else total), "itens": itens}
