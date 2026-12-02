"""Detalhe de Contas a Pagar Programado: o que compoe o card do BI.

O card (`kpis.py`, `/contas-pagar-programado`) soma
`DBProDash.dbo.vwFinanceiroContasPagar`, cuja definicao e:

    select Documento as QtdeDoc, Valor_Parcela as ValorTotal, Vencimento
    from DBMicrodata_DGB.dbo.VW_Pag_Titulo_Aberto
    where Empresa in ('13', '14')

Ou seja, o total do card e o **valor bruto da parcela** (`Valor_Parcela`), nao o
saldo. O detalhe usa a mesma janela e a mesma SQL de total do card para fechar
1:1; o saldo (`Valor_Saldo`) vai em cada item como informacao complementar.

A contagem do card e `COUNT(DISTINCT Documento)` - a tela nao soma os documentos
dos grupos, porque um documento pode ter varias parcelas e aparecer em mais de um
agrupamento.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from src.api.auth.escopos import ESCOPO_FINANCEIRO, exigir_escopo
from src.api.auth.usuarios import Usuario
from src.api.routers.kpis import LIMITE_VENCIMENTO, SQL_PAGAR_PROGRAMADO
from src.db import erp

router = APIRouter(tags=["contas-pagar-programado-detalhe"])

_financeiro = Annotated[Usuario | None, Depends(exigir_escopo(ESCOPO_FINANCEIRO))]

MESES_BR = (
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
MESES_CURTOS = (
    "",
    "jan",
    "fev",
    "mar",
    "abr",
    "mai",
    "jun",
    "jul",
    "ago",
    "set",
    "out",
    "nov",
    "dez",
)

SITUACOES = {
    "VENCIDO": "Vencido",
    "VENCE_HOJE": "Vence hoje",
    "VENCE_NO_MES": "Vence no mês",
    "A_VENCER": "A vencer",
}
ORDEM_SITUACAO = {chave: indice for indice, chave in enumerate(SITUACOES)}

SQL_TOTAIS = SQL_PAGAR_PROGRAMADO

SQL_ITENS = """
select v.Empresa as Empresa, v.Documento as Documento,
       rtrim(v.Serie) as Serie, rtrim(v.Parcela) as Parcela,
       v.Emissao as Emissao, v.Vencimento as Vencimento,
       v.Fornecedor as Fornecedor, v.Tipo_Fornec as Tipo_Fornec,
       cp.Razao_Nome_Cliente as Razao_Nome_Cliente,
       v.Total_Doc as Total_Doc, v.Valor_Parcela as Valor_Parcela,
       v.Valor_Baixas as Valor_Baixas, v.Valor_Saldo as Valor_Saldo,
       rtrim(v.Referente) as Referente
from DBMicrodata_DGB.dbo.VW_Pag_Titulo_Aberto v
left join DBMicrodata_DGB.dbo.Clientes_Principal cp
       on cp.Codigo = v.Fornecedor and cp.Tipo = v.Tipo_Fornec
where v.Empresa in ('13', '14')
  and v.Vencimento >= ? and v.Vencimento <= ?
order by v.Vencimento, v.Documento, v.Parcela
"""


def _texto(valor: Any) -> str:
    return valor.strip() if isinstance(valor, str) else ""


def _numero(valor: Any) -> float:
    if valor is None or valor == "":
        return 0.0
    return float(valor)


def _data(valor: Any) -> str | None:
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    return None


def _primeiro_dia(valor: date) -> date:
    return valor.replace(day=1)


def _proximo_mes(valor: date) -> date:
    inicio = _primeiro_dia(valor)
    return date(inicio.year + (inicio.month == 12), inicio.month % 12 + 1, 1)


def _situacao(vencimento: str | None, referencia: date, fim_mes: date) -> str:
    if not vencimento:
        return "A_VENCER"
    data = date.fromisoformat(vencimento)
    if data < referencia:
        return "VENCIDO"
    if data == referencia:
        return "VENCE_HOJE"
    if data < fim_mes:
        return "VENCE_NO_MES"
    return "A_VENCER"


def _item(linha: dict[str, Any], referencia: date, fim_mes: date) -> dict[str, Any]:
    vencimento = _data(linha.get("Vencimento"))
    situacao = _situacao(vencimento, referencia, fim_mes)
    dias_atraso = 0
    dias_a_vencer = 0
    if vencimento:
        data = date.fromisoformat(vencimento)
        if data < referencia:
            dias_atraso = (referencia - data).days
        elif data > referencia:
            dias_a_vencer = (data - referencia).days

    return {
        "empresa": _texto(linha.get("Empresa")),
        "documento": _texto(linha.get("Documento")),
        "serie": _texto(linha.get("Serie")),
        "parcela": _texto(linha.get("Parcela")),
        "emissao": _data(linha.get("Emissao")),
        "vencimento": vencimento,
        "fornecedor": _texto(linha.get("Fornecedor")),
        "tipo_fornecedor": _texto(linha.get("Tipo_Fornec")),
        "razao_social": _texto(linha.get("Razao_Nome_Cliente")),
        "total_documento": _numero(linha.get("Total_Doc")),
        "valor_parcela": _numero(linha.get("Valor_Parcela")),
        "valor_baixado": _numero(linha.get("Valor_Baixas")),
        "valor_saldo": _numero(linha.get("Valor_Saldo")),
        "referente": _texto(linha.get("Referente")),
        "situacao": situacao,
        "dias_atraso": dias_atraso,
        "dias_a_vencer": dias_a_vencer,
    }


def _agrupar_fornecedor(itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapa: dict[str, dict[str, Any]] = {}
    for item in itens:
        chave = f"{item['tipo_fornecedor']}:{item['fornecedor']}"
        atual = mapa.setdefault(
            chave,
            {
                "chave": chave,
                "fornecedor": item["fornecedor"],
                "tipo_fornecedor": item["tipo_fornecedor"],
                "razao_social": item["razao_social"] or f"Fornecedor {item['fornecedor']}",
                "parcelas": 0,
                "valor": 0.0,
            },
        )
        if not atual["razao_social"] or atual["razao_social"].startswith("Fornecedor "):
            atual["razao_social"] = item["razao_social"] or atual["razao_social"]
        atual["parcelas"] += 1
        atual["valor"] += item["valor_parcela"]
    return sorted(mapa.values(), key=lambda grupo: (-grupo["valor"], grupo["razao_social"]))


def _agrupar_por(itens: list[dict[str, Any]], campo: str) -> list[dict[str, Any]]:
    mapa: dict[str, dict[str, Any]] = {}
    for item in itens:
        chave = item[campo] or "-"
        atual = mapa.setdefault(chave, {campo: chave, "parcelas": 0, "valor": 0.0})
        atual["parcelas"] += 1
        atual["valor"] += item["valor_parcela"]
    return sorted(mapa.values(), key=lambda grupo: -grupo["valor"])


def _por_mes(itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapa: dict[str, dict[str, Any]] = {}
    for item in itens:
        vencimento = item["vencimento"]
        if not vencimento:
            continue
        mes = vencimento[:7]
        ano, numero_mes = (int(parte) for parte in mes.split("-"))
        atual = mapa.setdefault(
            mes,
            {
                "mes": mes,
                "rotulo": f"{MESES_CURTOS[numero_mes]}/{ano}",
                "parcelas": 0,
                "valor": 0.0,
            },
        )
        atual["parcelas"] += 1
        atual["valor"] += item["valor_parcela"]
    return [mapa[chave] for chave in sorted(mapa)]


def _por_situacao(itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grupos = _agrupar_por(itens, "situacao")
    for grupo in grupos:
        grupo["rotulo"] = SITUACOES.get(grupo["situacao"], grupo["situacao"])
    return sorted(grupos, key=lambda grupo: ORDEM_SITUACAO.get(grupo["situacao"], 99))


@router.get("/contas-pagar-programado-detalhe")
def contas_pagar_programado_detalhe(
    usuario: _financeiro,
    data: date | None = None,
) -> dict[str, Any]:
    """Titulos em aberto com vencimento no mes de referencia ou depois.

    A janela e a mesma do card: do 1o dia do mes de referencia ate
    `LIMITE_VENCIMENTO` (2050-12-31). `documentos`/`valor` vem da mesma consulta
    do card; `documentos_mes`/`valor_mes` sao o recorte do mes de referencia e
    `documentos_vencidos_mes`/`valor_vencidos_mes` separam os vencidos desse mes.
    """
    referencia = data or date.today()
    inicio_mes = _primeiro_dia(referencia)
    fim_mes = _proximo_mes(inicio_mes)

    linha = erp.query(
        SQL_TOTAIS, (fim_mes, fim_mes, inicio_mes, LIMITE_VENCIMENTO)
    )[0]
    linhas = erp.query(SQL_ITENS, (inicio_mes, LIMITE_VENCIMENTO))
    itens = [_item(linha, referencia, fim_mes) for linha in linhas]

    hoje = referencia.isoformat()
    vencidos = [
        item for item in itens if item["vencimento"] and item["vencimento"] < hoje
    ]
    documentos_vencidos = {item["documento"] for item in vencidos}
    valor_vencidos = sum(item["valor_parcela"] for item in vencidos)

    return {
        "referencia": {
            "hoje": referencia.isoformat(),
            "inicio_mes": inicio_mes.isoformat(),
            "fim_mes": fim_mes.isoformat(),
            "limite": LIMITE_VENCIMENTO.isoformat(),
            "mes": f"{inicio_mes.year}-{inicio_mes.month:02d}",
            "rotulo": f"{MESES_BR[inicio_mes.month]}/{inicio_mes.year}",
            "periodo": (
                f"{inicio_mes:%d/%m/%Y} a "
                f"{date.fromordinal(fim_mes.toordinal() - 1):%d/%m/%Y}"
            ),
        },
        "totais": {
            "documentos": int(linha["documentos"] or 0),
            "valor": _numero(linha["valor"]),
            "documentos_mes": int(linha["documentos_mes"] or 0),
            "valor_mes": _numero(linha["valor_mes"]),
            "documentos_vencidos_mes": len(documentos_vencidos),
            "valor_vencidos_mes": valor_vencidos,
            "parcelas": len(itens),
        },
        "itens": itens,
        "por_fornecedor": _agrupar_fornecedor(itens),
        "por_mes": _por_mes(itens),
        "por_empresa": _agrupar_por(itens, "empresa"),
        "por_situacao": _por_situacao(itens),
    }


__all__ = ["router"]
