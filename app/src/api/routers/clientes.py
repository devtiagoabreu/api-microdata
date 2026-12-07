"""Clientes do ERP para importacao no CRM (dgbcomex).

Fonte: `dbo.Clientes_Principal` (cliente e fornecedor na mesma tabela).
Somente leitura via `erp.query()`; escopo `faturamento:leitura`.

O retorno ja inclui os campos que o importador generico do dgbcomex usa
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`, `uf`)
e campos extras para exibicao, incluindo `ultimo_faturamento` e
`produtos_ultimo_faturamento` (ultima nota faturada do cliente).

Segue o mesmo padrao de queries que ja funciona em `crm.py`:
- esquema `raw` para tabelas de faturamento (`raw.fat_pedido`, `raw.fat_itens_pedido`)
- todas as colunas em lowercase
- juncao `c.codigo_cliente = p.cliente` e `i.empresa = p.empresa and i.pedido = p.pedido`
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["erp"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]

TIPO_CLIENTE = "c.tipo_entidade in ('C', 'A')"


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
            "(c.cgc_cliente like ? or c.codigo_cliente like ? "
            "or c.razao_nome_cliente like ? or c.cidade_cliente like ?)"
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
    if por_pagina < 0:
        por_pagina = 0
    if por_pagina > 0:
        por_pagina = max(1, min(por_pagina, 10000))

    where, params = _filtros(busca)

    total_linhas = erp.query(
        f"select count(*) as total from raw.clientes_principal c where {where}",
        tuple(params),
    )
    total = int(total_linhas[0]["total"] or 0) if total_linhas else 0

    paginacao_sql = ""
    query_params = list(params)
    if por_pagina > 0:
        offset = (pagina - 1) * por_pagina
        paginacao_sql = "offset ? rows fetch next ? rows only"
        query_params.extend([offset, por_pagina])

    # Query com LEFT JOIN simples seguindo o padrao de crm.py:
    # esquema raw, colunas lowercase, juncao c.codigo_cliente = p.cliente
    # Agregacao do ultimo faturamento e produtos feita no Python
    linhas = erp.query(
        f"""
        select
            c.codigo_cliente as codigo_cliente,
            c.razao_nome_cliente as razao_social,
            c.cgc_cliente as cgc,
            c.email_cliente as email,
            c.ddd1_cliente as ddd1,
            c.fone1_cliente as fone1,
            c.endereco_cliente as endereco,
            c.cidade_cliente as cidade,
            c.estado_cliente as uf,
            c.insc_estadual as insc_estadual,
            c.tipo_entidade as tipo_entidade,
            c.inativo as inativo,
            c.cliente_bloqueado as bloqueado,
            p.data_emissao as data_emissao,
            p.nr_nota as nr_nota,
            p.empresa as empresa,
            i.cod_produto as cod_produto,
            i.des_produto as des_produto
        from raw.clientes_principal c
        left join raw.fat_pedido p on p.cliente = c.codigo_cliente
           and p.flag_emitido = '1'
           and p.nr_nota <> ''
        left join raw.fat_itens_pedido i
            on i.empresa = p.empresa and i.pedido = p.pedido
        where {where}
        order by c.razao_nome_cliente, p.data_emissao desc, p.nr_nota desc, i.item
        {paginacao_sql}
        """,
        tuple(query_params),
    )

    # Agrupa por cliente, mantendo apenas a ultima nota e seus produtos
    clientes_map: dict[str, dict[str, Any]] = {}
    ordem: list[str] = []

    for linha in linhas:
        codigo = _texto(linha.get("codigo_cliente"))
        if not codigo:
            continue

        if codigo not in clientes_map:
            clientes_map[codigo] = {
                "id": codigo,
                "codigo_cliente": codigo,
                "nome": _texto(linha.get("razao_social")),
                "razao_social": _texto(linha.get("razao_social")),
                "cnpj": _texto(linha.get("cgc")) or codigo,
                "cnpj_cpf": _texto(linha.get("cgc")) or codigo,
                "email": _texto(linha.get("email")),
                "telefone": _telefone(linha.get("ddd1"), linha.get("fone1")),
                "endereco": _texto(linha.get("endereco")),
                "cidade": _texto(linha.get("cidade")),
                "uf": _texto(linha.get("uf")),
                "insc_estadual": _texto(linha.get("insc_estadual")),
                "tipo_entidade": _texto(linha.get("tipo_entidade")),
                "inativo": _booleano_sn(linha.get("inativo")),
                "bloqueado": _booleano_sn(linha.get("bloqueado")),
                "ultimo_faturamento": None,
                "produtos_ultimo_faturamento": None,
            }
            ordem.append(codigo)

        cliente = clientes_map[codigo]
        data_emissao = linha.get("data_emissao")
        nr_nota = linha.get("nr_nota")

        # Se ainda nao tem ultima faturacao ou esta nota eh mais recente, atualiza
        cliente_data = cliente["ultimo_faturamento"]
        if data_emissao is not None and (
            cliente_data is None or str(data_emissao) > cliente_data
        ):
            cliente["ultimo_faturamento"] = str(data_emissao)
            produtos: list[str] = []
            cod = _texto(linha.get("cod_produto"))
            des = _texto(linha.get("des_produto"))
            if cod and des:
                produtos.append(f"{cod}-{des}")
            elif cod:
                produtos.append(cod)
            elif des:
                produtos.append(des)
            cliente["produtos_ultimo_faturamento"] = ", ".join(produtos) if produtos else None

    itens = [clientes_map[c] for c in ordem]

    return {
        "paginacao": _paginacao(total, pagina, por_pagina if por_pagina > 0 else total),
        "itens": itens,
    }
