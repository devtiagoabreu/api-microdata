"""Clientes do ERP para importacao no CRM (dgbcomex).

Fonte: `dbo.Clientes_Principal` (cliente e fornecedor na mesma tabela).
Somente leitura via `erp.query()`; escopo `faturamento:leitura`.

O retorno ja inclui os campos que o importador generico do dgbcomex usa
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`, `uf`)
e campos extras para exibicao, incluindo `ultimo_faturamento` e
`produtos_ultimo_faturamento` (ultima nota faturada do cliente).

Todas as tabelas do ERP estao no schema `dbo`.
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
    if por_pagina < 0:
        por_pagina = 0
    if por_pagina > 0:
        por_pagina = max(1, min(por_pagina, 10000))

    where, params = _filtros(busca)

    # --- Query principal: clientes (schema dbo, sem limite quando por_pagina=0) ---
    paginacao_sql = ""
    query_params = list(params)
    if por_pagina > 0:
        offset = (pagina - 1) * por_pagina
        paginacao_sql = "offset ? rows fetch next ? rows only"
        query_params.extend([offset, por_pagina])

    linhas = erp.query(
        f"""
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
            c.Cliente_Bloqueado as bloqueado
        from dbo.Clientes_Principal c
        where {where}
        order by c.Razao_Nome_Cliente
        {paginacao_sql}
        """,
        tuple(query_params),
    )

    # --- Enriquecimento com ultimo faturamento e produtos ---
    fat_por_cliente: dict[str, list[dict[str, Any]]] = {}
    erro_faturamento: str | None = None

    try:
        fat_linhas = erp.query(
            """
            select top 50000
                p.Cliente as codigo_cliente,
                p.Data_Emissao as data_emissao,
                p.Nr_Nota as nr_nota,
                p.Empresa as empresa,
                p.Vr_Nota as vr_nota,
                i.Cod_Produto as cod_produto,
                i.Des_Produto as des_produto,
                i.Item as item
            from dbo.Fat_Pedido p
            left join dbo.Fat_Itens_Pedido i
                on i.Empresa = p.Empresa and i.Pedido = p.Pedido
            where p.Flag_Emitido = '1'
              and p.Ent_Sai = 'S'
              and p.Nr_Nota <> ''
              and i.Cod_Produto is not null
              and i.Cod_Produto <> ''
            order by p.Cliente, p.Data_Emissao desc, p.Pedido desc, i.Item
            """,
            (),
        )
        for linha in fat_linhas:
            codigo = _texto(linha.get("codigo_cliente"))
            if not codigo:
                continue
            fat_por_cliente.setdefault(codigo, []).append(linha)
    except Exception as exc:  # noqa: BLE001
        erro_faturamento = str(exc)

    # Preenche cada cliente com seu unico faturamento (ja filtrado no SQL)
    for linha in linhas:
        codigo = _texto(linha.get("codigo_cliente"))
        if not codigo or codigo not in fat_por_cliente:
            continue

        faturas = fat_por_cliente[codigo]
        mais_recente = None
        valor_total = None
        for fat in faturas:
            de = fat.get("data_emissao")
            if de is not None and (mais_recente is None or str(de) > mais_recente):
                mais_recente = str(de)
                valor_total = fat.get("vr_nota")

        if mais_recente:
            linha["ultimo_faturamento"] = mais_recente
            if valor_total is not None:
                try:
                    linha["valor_total_faturamento"] = float(valor_total)
                except (TypeError, ValueError):
                    linha["valor_total_faturamento"] = valor_total
            produtos: list[str] = []
            codigos_vistos: set[str] = set()
            for fat in faturas:
                if str(fat.get("data_emissao")) != mais_recente:
                    continue
                cod = _texto(fat.get("cod_produto"))
                des = _texto(fat.get("des_produto"))
                if not cod or cod in codigos_vistos:
                    continue
                codigos_vistos.add(cod)
                if cod and des:
                    produtos.append(f"{cod}-{des}")
                elif cod:
                    produtos.append(cod)
                elif des:
                    produtos.append(des)
            if produtos:
                linha["produtos_ultimo_faturamento"] = ", ".join(produtos)

    itens = []
    for linha in linhas:
        codigo = _texto(linha.get("codigo_cliente"))
        if not codigo:
            continue
        cnpj = _texto(linha.get("cgc")) or codigo
        itens.append(
            {
                "id": codigo,
                "codigo_cliente": codigo,
                "nome": _texto(linha.get("razao_social")),
                "razao_social": _texto(linha.get("razao_social")),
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
                "ultimo_faturamento": linha.get("ultimo_faturamento"),
                "produtos_ultimo_faturamento": linha.get("produtos_ultimo_faturamento"),
                "valor_total_faturamento": linha.get("valor_total_faturamento"),
            }
        )

    return {
        "paginacao": _paginacao(total, pagina, por_pagina if por_pagina > 0 else total),
        "itens": itens,
        "erro_faturamento": erro_faturamento,
    }
