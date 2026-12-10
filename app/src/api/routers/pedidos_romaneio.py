"""Pedidos separados (romaneados) aguardando faturamento.

Consulta o ERP (SQL Server) para encontrar pedidos que ja possuem romaneio
(`Fat_Pedido.Romaneio` preenchido) mas ainda nao foram faturados
(`Fat_Pedido.Nr_Nota` vazio).

Somente leitura via `erp.query()` — escopo `faturamento:leitura`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["crm"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]

# Pedidos com romaneio mas sem nota fiscal de saída (não faturados).
# Filtra pedidos cujo romaneio NÃO foi faturado por outro pedido
# (existe outro registro em Fat_Pedido com mesmo Romaneio e Nr_Nota preenchido).
SQL_PEDIDOS_ROMANEADOS_NAO_FATURADOS = """
select
    p.Empresa as empresa,
    p.Pedido as pedido,
    p.Cliente as cliente,
    p.Romaneio as romaneio,
    p.Vr_Nota as valor_nota
from dbo.Fat_Pedido p
where p.Romaneio is not null
  and ltrim(rtrim(p.Romaneio)) <> ''
  and (p.Nr_Nota is null or ltrim(rtrim(p.Nr_Nota)) = '')
  and not exists (
      select 1 from dbo.Fat_Pedido p2
      where p2.Romaneio = p.Romaneio
        and p2.Nr_Nota is not null
        and ltrim(rtrim(p2.Nr_Nota)) <> ''
  )
order by p.Pedido
"""

# Metragem e rolos dos pedidos (agrupado por empresa+pedido).
SQL_METRAGEM_POR_PEDIDO = """
select
    i.Empresa as empresa,
    i.Pedido as pedido,
    sum(coalesce(i.Metros, 0)) as metros,
    count(distinct i.Item) as qtde_rolos
from dbo.Fat_Itens_Pedido i
group by i.Empresa, i.Pedido
"""

# Faturamento do mês (notas emitidas) para cálculo do percentual.
SQL_FATURAMENTO_MES = """
select sum(coalesce(p.Vr_Nota, 0)) as faturamento_mes
from dbo.Fat_Pedido p
where p.Nr_Nota is not null
  and ltrim(rtrim(p.Nr_Nota)) <> ''
  and p.Flag_Emitido = '1'
  and p.Data_Emissao >= ?
  and p.Data_Emissao < ?
"""


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        valor = str(valor)
    limpo = valor.strip()
    return limpo or None


def _numero(valor: Any) -> float | None:
    if valor is None:
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _mes_referencia(data_str: str | None) -> tuple[date, date]:
    """Retorna (primeiro_dia_mes, primeiro_dia_mes_seguinte) da data informada."""
    if data_str:
        try:
            ref = datetime.strptime(data_str, "%Y-%m-%d").date()
        except ValueError:
            ref = date.today()
    else:
        ref = date.today()
    primeiro = ref.replace(day=1)
    if primeiro.month == 12:
        seguinte = primeiro.replace(year=primeiro.year + 1, month=1)
    else:
        seguinte = primeiro.replace(month=primeiro.month + 1)
    return primeiro, seguinte


@router.get("/crm/pedidos-romaneio-sem-faturamento")
def pedidos_romaneio_sem_faturamento(
    data: str | None = Query(
        None, description="Data de referência (YYYY-MM-DD) para o mês do faturamento atual"
    ),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Pedidos separados (romaneados) que ainda não foram faturados.

    Retorna um único objeto com totais agregados (sem paginação):
    - valor_total_pedidos: soma do valor dos pedidos romaneados não faturados
    - metragem_total: soma dos metros dos itens desses pedidos
    - qtde_pedidos: quantidade de pedidos distintos
    - qtde_rolos_romaneados: quantidade total de itens/rolos romaneados
    - percentual_faturamento_atual: percentual do valor total ref. ao faturamento do mês
    """
    primeiro, seguinte = _mes_referencia(data)

    # 1) Pedidos com romaneio mas não faturados.
    pedidos = erp.query(SQL_PEDIDOS_ROMANEADOS_NAO_FATURADOS)

    chaves_pedidos = set()
    pedidos_validos = []
    for linha in pedidos:
        emp = _texto(linha.get("empresa"))
        ped = _texto(linha.get("pedido"))
        nr_nota = _texto(linha.get("nr_nota"))
        romaneio = _texto(linha.get("romaneio"))
        if not emp or not ped or not romaneio:
            continue
        if nr_nota:  # já faturado
            continue
        pedidos_validos.append(linha)
        chaves_pedidos.add((emp, ped))

    # 2) Metragem e rolos por pedido (todos, depois filtra em memória).
    metricas = erp.query(SQL_METRAGEM_POR_PEDIDO)
    metrica_por_chave: dict[tuple[str, str], dict[str, Any]] = {}
    for linha in metricas:
        emp = _texto(linha.get("empresa"))
        ped = _texto(linha.get("pedido"))
        if emp and ped:
            metrica_por_chave[(emp, ped)] = {
                "metros": _numero(linha.get("metros")) or 0.0,
                "qtde_rolos": int(linha.get("qtde_rolos") or 0),
            }

    # 3) Faturamento do mês de referência.
    faturamento_mes_rows = erp.query(
        SQL_FATURAMENTO_MES, (primeiro.isoformat(), seguinte.isoformat())
    )
    faturamento_mes_val = None
    if faturamento_mes_rows:
        faturamento_mes_val = _numero(faturamento_mes_rows[0].get("faturamento_mes"))
    faturamento_mes = faturamento_mes_val if faturamento_mes_val is not None else 0.0

    # 4) Agrega totais dos pedidos romaneados não faturados.
    valor_total = 0.0
    metragem_total = 0.0
    qtde_pedidos = 0
    qtde_rolos = 0

    for linha in pedidos_validos:
        emp = _texto(linha.get("empresa"))
        ped = _texto(linha.get("pedido"))
        if not emp or not ped:
            continue
        qtde_pedidos += 1
        valor_total += _numero(linha.get("valor_nota")) or 0.0
        met = metrica_por_chave.get((emp, ped))
        if met:
            metragem_total += met["metros"]
            qtde_rolos += met["qtde_rolos"]

    # Percentual como fração (0.029): o formatarKpi do frontend (formato "pct")
    # multiplica por 100 para exibição, resultando em 2,90%.
    percentual = (valor_total / faturamento_mes) if faturamento_mes else 0.0

    return {
        "paginacao": {"total": qtde_pedidos, "pagina": 1, "por_pagina": qtde_pedidos or 1, "total_paginas": 1},
        "itens": [],
        "resumo": {
            "valor_total_pedidos": round(valor_total, 2),
            "metragem_total": round(metragem_total, 2),
            "qtde_pedidos": qtde_pedidos,
            "qtde_rolos_romaneados": qtde_rolos,
            "percentual_faturamento_atual": round(percentual, 2),
            "faturamento_mes_referencia": round(faturamento_mes, 2),
            "mes_referencia": primeiro.isoformat(),
        },
    }


# Detalhe paginado dos pedidos romeados não faturados (para a tela de detalhe do card).
SQL_PEDIDOS_DETALHE = """
select
    p.Empresa as empresa,
    p.Pedido as pedido,
    p.Cliente as cliente,
    ltrim(rtrim(p.Romaneio)) as romaneio,
    p.Vr_Nota as valor_nota,
    p.Data_Emissao as data_pedido,
    coalesce(m.metros, 0) as metros,
    coalesce(m.qtde_rolos, 0) as qtde_rolos
from dbo.Fat_Pedido p
left join (
    select i.Empresa as empresa, i.Pedido as pedido,
           sum(coalesce(i.Metros, 0)) as metros,
           count(distinct i.Item) as qtde_rolos
    from dbo.Fat_Itens_Pedido i
    group by i.Empresa, i.Pedido
) m on m.empresa = p.Empresa and m.pedido = p.Pedido
where p.Romaneio is not null
  and ltrim(rtrim(p.Romaneio)) <> ''
  and (p.Nr_Nota is null or ltrim(rtrim(p.Nr_Nota)) = '')
  and not exists (
      select 1 from dbo.Fat_Pedido p2
      where p2.Romaneio = p.Romaneio
        and p2.Nr_Nota is not null
        and ltrim(rtrim(p2.Nr_Nota)) <> ''
  )
order by p.Pedido
offset ? rows fetch next ? rows only
"""

SQL_PEDIDOS_DETALHE_TOTAL = """
select count(*) as total
from dbo.Fat_Pedido p
where p.Romaneio is not null
  and ltrim(rtrim(p.Romaneio)) <> ''
  and (p.Nr_Nota is null or ltrim(rtrim(p.Nr_Nota)) = '')
  and not exists (
      select 1 from dbo.Fat_Pedido p2
      where p2.Romaneio = p.Romaneio
        and p2.Nr_Nota is not null
        and ltrim(rtrim(p2.Nr_Nota)) <> ''
  )
"""


@router.get("/crm/pedidos-romaneio-sem-faturamento/detalhe")
def pedidos_romaneio_sem_faturamento_detalhe(
    pagina: int = Query(1, ge=1, description="Página (começa em 1)"),
    por_pagina: int = Query(50, ge=1, le=500, description="Itens por página"),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista paginada dos pedidos separados (romaneados) que ainda não foram faturados.

    Cada item traz empresa, pedido, cliente, romaneio, valor, metragem e qtde de rolos.
    """
    total_rows = erp.query(SQL_PEDIDOS_DETALHE_TOTAL)
    total = int(_numero(total_rows[0].get("total")) or 0) if total_rows else 0

    offset = (pagina - 1) * por_pagina
    linhas = erp.query(SQL_PEDIDOS_DETALHE, (offset, por_pagina))

    itens = []
    for linha in linhas:
        itens.append({
            "empresa": _texto(linha.get("empresa")),
            "pedido": _texto(linha.get("pedido")),
            "cliente": _texto(linha.get("cliente")),
            "romaneio": _texto(linha.get("romaneio")),
            "data_pedido": _texto(linha.get("data_pedido")),
            "valor_nota": round(_numero(linha.get("valor_nota")) or 0.0, 2),
            "metros": round(_numero(linha.get("metros")) or 0.0, 2),
            "qtde_rolos": int(_numero(linha.get("qtde_rolos")) or 0),
        })

    total_paginas = (total + por_pagina - 1) // por_pagina if por_pagina else 0

    return {
        "paginacao": {
            "total": total,
            "pagina": pagina,
            "por_pagina": por_pagina,
            "total_paginas": total_paginas,
        },
        "itens": itens,
    }


# Peças do romaneio (para o detalhe do card no BI).
# As peças estão vinculadas ao Romaneio no ERP, não diretamente ao pedido.
# Vários pedidos podem compartilhar o mesmo romaneio, então filtramos apenas
# pelo romaneio para mostrar TODAS as peças dele.
# O Romaneio é char no SQL Server e pode vir com espaços à direita,
# então fazemos trim na comparação.
SQL_PECAS_POR_PEDIDO = """
select
    i.Romaneio as romaneio,
    i.Nro_Peca as nro_peca,
    i.Produto as produto,
    i.Cor as cor,
    i.Desenho as desenho,
    i.Categoria as categoria,
    i.Qtde as qtde,
    i.Peso as peso,
    i.Vr_Unitario as vr_unitario,
    i.Vr_Total as vr_total,
    i.Largura as largura,
    i.Mts_Rolo as mts_rolo,
    i.Nro_Item_Pedido as item_pedido,
    i.Situacao as situacao
from dbo.Car_Itens_Romaneio i
where ltrim(rtrim(i.Romaneio)) = ltrim(rtrim(?))
  and (? is null or i.Nro_Item_Pedido = ?)
order by i.Nro_Peca
offset ? rows fetch next ? rows only
"""


SQL_PECAS_POR_PEDIDO_TOTAL = """
select count(*) as total
from dbo.Car_Itens_Romaneio i
where ltrim(rtrim(i.Romaneio)) = ltrim(rtrim(?))
  and (? is null or i.Nro_Item_Pedido = ?)
"""


@router.get("/crm/pedidos-romaneio-sem-faturamento/detalhe/pecas")
def pecas_por_pedido(
    empresa: str = Query(..., description="Empresa do pedido"),
    pedido: str = Query(..., description="Número do pedido"),
    romaneio: str = Query(..., description="Número do romaneio"),
    item: int | None = Query(None, description="Número do item do pedido (opcional)"),
    pagina: int = Query(1, ge=1, description="Página (começa em 1)"),
    por_pagina: int = Query(50, ge=1, le=500, description="Itens por página"),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista paginada das peças do romaneio de um pedido.

    As peças são buscadas pelo número do romaneio no ERP.
    Cada peça traz romaneio, número da peça, produto, cor, desenho, categoria,
    quantidade, peso, valores, largura, metros do rolo e situação.
    """
    total_rows = erp.query(
        SQL_PECAS_POR_PEDIDO_TOTAL,
        (romaneio, item, item),
    )
    total = int(_numero(total_rows[0].get("total")) or 0) if total_rows else 0

    offset = (pagina - 1) * por_pagina
    linhas = erp.query(
        SQL_PECAS_POR_PEDIDO,
        (romaneio, item, item, offset, por_pagina),
    )

    pecas = []
    for linha in linhas:
        pecas.append({
            "romaneio": _texto(linha.get("romaneio")),
            "nro_peca": _texto(linha.get("nro_peca")),
            "produto": _texto(linha.get("produto")),
            "cor": _texto(linha.get("cor")),
            "desenho": _texto(linha.get("desenho")),
            "categoria": _texto(linha.get("categoria")),
            "qtde": round(_numero(linha.get("qtde")) or 0.0, 2),
            "peso": round(_numero(linha.get("peso")) or 0.0, 2),
            "vr_unitario": round(_numero(linha.get("vr_unitario")) or 0.0, 2),
            "vr_total": round(_numero(linha.get("vr_total")) or 0.0, 2),
            "largura": _texto(linha.get("largura")),
            "mts_rolo": round(_numero(linha.get("mts_rolo")) or 0.0, 2),
            "item_pedido": int(_numero(linha.get("item_pedido")) or 0),
            "situacao": _texto(linha.get("situacao")),
        })

    total_paginas = (total + por_pagina - 1) // por_pagina if por_pagina else 0

    return {
        "paginacao": {
            "total": total,
            "pagina": pagina,
            "por_pagina": por_pagina,
            "total_paginas": total_paginas,
        },
        "itens": pecas,
        "filtro": {
            "empresa": empresa,
            "pedido": pedido,
            "romaneio": romaneio,
            "item": item,
        },
    }
