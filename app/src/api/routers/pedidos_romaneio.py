"""Pedidos separados (romaneados) aguardando faturamento.

Consulta o ERP (SQL Server, somente leitura) nas tabelas base de expedicao e
faturamento — sem depender da view VW_CarPedidosRomaneioNF (que tem subqueries
escalares e colunas diferentes das esperadas).

Regras de negocio:
- Romaneio com cabecalho separado: Car_Romaneio.Status = 'S';
- Itens de venda/faturamento: Car_Itens_Romaneio.Tipo in ('V', 'F');
- Romaneio vinculado a um pedido de carteira: Car_Itens_Romaneio.Pedido preenchido
  (exclui transferencias internas sem pedido);
- Ainda nao faturado: a NF do romaneio e localizada em Fat_Pedido pelo par
  (Empresa_NF, Pedido_NF) do Car_Romaneio; entra quando Nr_Nota esta vazio/NULL
  (Car_Romaneio.Nota_Fiscal e Fat_Pedido.Romaneio nao sao confiaveis);
- Agrupamento em (empresa do pedido, pedido, romaneio): uma linha por par
  pedido+romaneio no detalhe, e qtde_pedidos conta pares (empresa, pedido) distintos
  no resumo (um mesmo pedido pode ter mais de um romaneio).

Somente leitura via erp.query() — escopo faturamento:leitura.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from src.api.auth.escopos import ESCOPO_FATURAMENTO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.db import erp

router = APIRouter(tags=["crm"])

_faturamento = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FATURAMENTO))]

# Juncoes e filtros comuns ao resumo e ao detalhe. Fat_Pedido e Car_Pedido tem PK
# (Empresa, Pedido) e Clientes_Principal tem PK (Codigo_Cliente), entao esses LEFT
# JOINs nunca multiplicam as pecas de Car_Itens_Romaneio.
_BASE_FROM_WHERE = """
from dbo.Car_Romaneio cr
inner join dbo.Car_Itens_Romaneio cir
    on cir.Empresa = cr.Empresa
   and cir.Romaneio = cr.Romaneio
   and cir.Tipo in ('V', 'F')
left join dbo.Fat_Pedido fp
    on fp.Empresa = cr.Empresa_NF
   and fp.Pedido = cr.Pedido_NF
left join dbo.Car_Pedido cp
    on cp.Empresa = cir.Empresa_Pedido
   and cp.Pedido = cir.Pedido
left join dbo.CLIENTES_PRINCIPAL b
    on b.CODIGO_CLIENTE = cr.Cliente
where cr.Status = 'S'
  and cr.Romaneio is not null
  and ltrim(rtrim(cr.Romaneio)) <> ''
  and cir.Pedido is not null
  and ltrim(rtrim(cir.Pedido)) <> ''
  and (fp.Nr_Nota is null or ltrim(rtrim(fp.Nr_Nota)) = '')
"""

_GROUP_BY = "group by ltrim(rtrim(cir.Empresa_Pedido)), ltrim(rtrim(cir.Pedido)), ltrim(rtrim(cr.Romaneio))"

_SELECT_COLS = """
select
    ltrim(rtrim(cir.Empresa_Pedido)) as empresa,
    ltrim(rtrim(cir.Pedido)) as pedido,
    max(ltrim(rtrim(b.RAZAO_NOME_CLIENTE))) as razao_social,
    max(ltrim(rtrim(cr.Cliente))) as cliente,
    ltrim(rtrim(cr.Romaneio)) as romaneio,
    min(cp.DATA_PEDIDO) as data_pedido,
    max(cr.Data_Rom) as data_romaneio,
    count(*) as qtde_rolos,
    sum(coalesce(cir.Qtde, 0)) as metragem,
    sum(coalesce(cir.Vr_Total, 0)) as valor_nota
"""

# Uma linha por (empresa, pedido, romaneio) — usada no resumo (sem paginacao).
SQL_PEDIDOS_ROMANEADOS_NAO_FATURADOS = (
    f"{_SELECT_COLS}{_BASE_FROM_WHERE}{_GROUP_BY}"
)

# Faturamento do mes (notas de saida emitidas) para calculo do percentual.
SQL_FATURAMENTO_MES = """
select sum(coalesce(p.Vr_Nota, 0)) as faturamento_mes
from dbo.Fat_Pedido p
where p.Nr_Nota is not null
  and ltrim(rtrim(p.Nr_Nota)) <> ''
  and p.Flag_Emitido = '1'
  and p.Ent_Sai = 'S'
  and p.Data_Emissao >= ?
  and p.Data_Emissao < ?
"""

# Detalhe paginado dos pedidos separados nao faturados (para a tela de detalhe).
SQL_PEDIDOS_DETALHE = (
    f"{_SELECT_COLS}{_BASE_FROM_WHERE}{_GROUP_BY}\n"
    "order by max(cr.Data_Rom) desc, ltrim(rtrim(cir.Empresa_Pedido)), "
    "ltrim(rtrim(cir.Pedido)), ltrim(rtrim(cr.Romaneio))\n"
    "offset ? rows fetch next ? rows only\n"
)

SQL_PEDIDOS_DETALHE_TOTAL = f"""
select count(*) as total
from (
    select ltrim(rtrim(cir.Empresa_Pedido)) as empresa,
           ltrim(rtrim(cir.Pedido)) as pedido,
           ltrim(rtrim(cr.Romaneio)) as romaneio
    {_BASE_FROM_WHERE}
    {_GROUP_BY}
) t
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


def _data_iso(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    texto = str(valor).strip()
    return texto[:10] if texto else None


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
        None, description="Data de referencia (YYYY-MM-DD) para o mes do faturamento atual"
    ),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Resumo dos pedidos separados (romaneados) que ainda nao foram faturados.

    Retorna um unico objeto com totais agregados:
    - valor_total_pedidos: soma de Vr_Total das pecas romaneadas nao faturadas
    - metragem_total: soma de Qtde (metros) das pecas romaneadas nao faturadas
    - qtde_pedidos: quantidade de pedidos distintos (empresa + pedido)
    - qtde_rolos_romaneados: quantidade total de pecas/rolos romaneados
    - percentual_faturamento_atual: fracao do valor total ref. ao faturamento do mes
    """
    primeiro, seguinte = _mes_referencia(data)

    linhas = erp.query(SQL_PEDIDOS_ROMANEADOS_NAO_FATURADOS)

    valor_total = 0.0
    metragem_total = 0.0
    pedidos_distintos: set[tuple[str, str]] = set()
    qtde_rolos = 0

    for linha in linhas:
        emp = _texto(linha.get("empresa")) or ""
        ped = _texto(linha.get("pedido")) or ""
        if not emp or not ped:
            continue
        pedidos_distintos.add((emp, ped))
        valor_total += _numero(linha.get("valor_nota")) or 0.0
        metragem_total += _numero(linha.get("metragem")) or 0.0
        qtde_rolos += int(_numero(linha.get("qtde_rolos")) or 0)

    qtde_pedidos = len(pedidos_distintos)

    faturamento_mes_rows = erp.query(
        SQL_FATURAMENTO_MES, (primeiro.isoformat(), seguinte.isoformat())
    )
    faturamento_mes_val = (
        _numero(faturamento_mes_rows[0].get("faturamento_mes")) if faturamento_mes_rows else None
    )
    faturamento_mes = faturamento_mes_val if faturamento_mes_val is not None else 0.0

    # Percentual como fracao (0.029): o formatarKpi do frontend (formato "pct")
    # multiplica por 100 para exibicao, resultando em 2,90%.
    percentual = (valor_total / faturamento_mes) if faturamento_mes else 0.0

    return {
        "paginacao": {
            "total": qtde_pedidos,
            "pagina": 1,
            "por_pagina": qtde_pedidos or 1,
            "total_paginas": 1,
        },
        "itens": [],
        "resumo": {
            "valor_total_pedidos": round(valor_total, 2),
            "metragem_total": round(metragem_total, 2),
            "qtde_pedidos": qtde_pedidos,
            "qtde_rolos_romaneados": qtde_rolos,
            "percentual_faturamento_atual": round(percentual, 6),
            "faturamento_mes_referencia": round(faturamento_mes, 2),
            "mes_referencia": primeiro.isoformat(),
        },
    }


@router.get("/crm/pedidos-romaneio-sem-faturamento/detalhe")
def pedidos_romaneio_sem_faturamento_detalhe(
    pagina: int = Query(1, ge=1, description="Pagina (comeca em 1)"),
    por_pagina: int = Query(50, ge=1, le=500, description="Itens por pagina"),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista paginada dos pedidos separados (romaneados) que ainda nao foram faturados.

    Cada item traz empresa, pedido, cliente (CNPJ/CPF), razao_social, romaneio,
    data_pedido, data_romaneio, valor_nota, metros e qtde_rolos.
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
            "razao_social": _texto(linha.get("razao_social")),
            "romaneio": _texto(linha.get("romaneio")),
            "data_pedido": _data_iso(linha.get("data_pedido")),
            "data_romaneio": _data_iso(linha.get("data_romaneio")),
            "valor_nota": round(_numero(linha.get("valor_nota")) or 0.0, 2),
            "metros": round(_numero(linha.get("metragem")) or 0.0, 2),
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


# Pecas do romaneio (para o modal de detalhe do card no BI).
# As pecas estao vinculadas ao Romaneio no ERP (Car_Itens_Romaneio.Romaneio),
# entao buscamos todas as pecas do romaneio (Tipo V/F, como no resumo/detalhe).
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
where i.Romaneio = ?
  and i.Tipo in ('V', 'F')
  and (? is null or i.Nro_Item_Pedido = ?)
order by i.Nro_Peca
offset ? rows fetch next ? rows only
"""

SQL_PECAS_POR_PEDIDO_TOTAL = """
select count(*) as total
from dbo.Car_Itens_Romaneio i
where i.Romaneio = ?
  and i.Tipo in ('V', 'F')
  and (? is null or i.Nro_Item_Pedido = ?)
"""


@router.get("/crm/pedidos-romaneio-sem-faturamento/detalhe/pecas")
def pecas_por_pedido(
    empresa: str = Query(..., description="Empresa do pedido"),
    pedido: str = Query(..., description="Numero do pedido"),
    romaneio: str = Query(..., description="Numero do romaneio"),
    item: int | None = Query(None, description="Numero do item do pedido (opcional)"),
    pagina: int = Query(1, ge=1, description="Pagina (comeca em 1)"),
    por_pagina: int = Query(50, ge=1, le=500, description="Itens por pagina"),
    usuario: _faturamento = None,
) -> dict[str, Any]:
    """Lista paginada das pecas do romaneio de um pedido.

    As pecas sao buscadas pelo numero do romaneio no ERP.
    Cada peca traz romaneio, numero da peca, produto, cor, desenho, categoria,
    quantidade, peso, valores, largura, metros do rolo e situacao.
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
