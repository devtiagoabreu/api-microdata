"""Clientes do ERP para importacao no CRM (dgbcomex).

Fonte: `raw.clientes_principal` (cliente e fornecedor na mesma tabela).
Somente leitura via `erp.query()`; escopo `faturamento:leitura`.

O retorno ja inclui os campos que o importador generico do dgbcomex usa
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`, `uf`)
e campos extras para exibicao, incluindo `ultimo_faturamento` e
`produtos_ultimo_faturamento` (ultima nota faturada do cliente).

Segue o mesmo padrao de queries que ja funciona em `crm.py`:
- esquema `raw` para tabelas de faturamento
- todas as colunas em lowercase
- juncao c.codigo_cliente = p.cliente e i.empresa = p.empresa and i.pedido = p.pedido

Em caso de erro na consulta de faturamento, o erro e capturado e retornado
no campo `erro_faturamento` sem quebrar a listagem dos clientes.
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

    # Query principal: clientes (mesmo padrao que ja funciona)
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
            c.cliente_bloqueado as bloqueado
        from raw.clientes_principal c
        where {where}
        order by c.razao_nome_cliente
        {paginacao_sql}
        """,
        tuple(query_params),
    )

    # Tenta enriquecer com ultimo faturamento e produtos (se as tabelas existirem)
    erro_faturamento: str | None = None
    try:
        fat_linhas = erp.query(
            """
            select
                p.cliente as codigo_cliente,
                p.data_emissao as data_emissao,
                p.nr_nota as nr_nota,
                p.empresa as empresa,
                i.cod_produto as cod_produto,
                i.des_produto as des_produto,
                i.item as item
            from raw.fat_pedido p
            left join raw.fat_itens_pedido i
                on i.empresa = p.empresa and i.pedido = p.pedido
            where p.flag_emitido = '1'
              and p.nr_nota <> ''
            order by p.cliente, p.data_emissao desc, p.nr_nota desc, i.item
            """,
            (),
        )

        # Indexa faturamento por cliente
        fat_por_cliente: dict[str, list[dict[str, Any]]] = {}
        for linha in fat_linhas:
            codigo = _texto(linha.get("codigo_cliente"))
            if not codigo:
                continue
            fat_por_cliente.setdefault(codigo, []).append(linha)

        # Preenche cada cliente com seu ultimo faturamento
        for linha in linhas:
            codigo = _texto(linha.get("codigo_cliente"))
            if not codigo or codigo not in fat_por_cliente:
                continue

            faturas = fat_por_cliente[codigo]
            # Pega a mais recente
            mais_recente = None
            for fat in faturas:
                de = fat.get("data_emissao")
                if de is not None and (mais_recente is None or str(de) > mais_recente):
                    mais_recente = str(de)

            if mais_recente:
                linha["ultimo_faturamento"] = mais_recente
                # Produtos da nota mais recente
                produtos: list[str] = []
                for fat in faturas:
                    if str(fat.get("data_emissao")) == mais_recente:
                        cod = _texto(fat.get("cod_produto"))
                        des = _texto(fat.get("des_produto"))
                        if cod and des:
                            produtos.append(f"{cod}-{des}")
                        elif cod:
                            produtos.append(cod)
                        elif des:
                            produtos.append(des)
                if produtos:
                    linha["produtos_ultimo_faturamento"] = ", ".join(produtos)
    except Exception as exc:  # noqa: BLE001
        erro_faturamento = str(exc)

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
            }
        )

    return {
        "paginacao": _paginacao(total, pagina, por_pagina if por_pagina > 0 else total),
        "itens": itens,
        "erro_faturamento": erro_faturamento,
    }
