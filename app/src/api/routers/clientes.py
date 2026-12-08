"""Clientes do ERP para importacao no CRM (dgbcomex).

Fonte: `dbo.Clientes_Principal` (cliente e fornecedor na mesma tabela).
Somente leitura via `erp.query()`; escopo `faturamento:leitura`.

O retorno ja inclui os campos que o importador generico do dgbcomex usa
(`nome`, `razao_social`, `cnpj`, `email`, `telefone`, `endereco`, `cidade`,
`uf`, `celular`, `contato`, `segmento`, `bairro`, `cep`, `numero`,
`complemento`, `inscricao_estadual`, `inscricao_municipal`, `site`) e campos
extras para exibicao:

- `ultimo_faturamento`: data de emissao da ULTIMA nota de saida emitida;
- `valor_total_faturamento`: `Fat_Pedido.Vr_Nota` dessa nota;
- `produtos_ultimo_faturamento`: lista `codigo-descricao` dos itens da nota,
  deduplicada e separada por virgula (ex.: `000014-VELUDO CONFORT, 000015-VELUDINHO`).

Regras de negocio embutidas (ver `docs/crm-clientes-importacao.md`):

- todas as tabelas do ERP estao no schema `dbo`;
- `Fat_Pedido.Cliente` guarda o **CNPJ** (igual a `Clientes_Principal.CGC_Cliente`,
  que por sua vez e igual a `Codigo_Cliente` neste ERP);
- itens de `Fat_Itens_Pedido` com `Cod_Produto` vazio sao linhas de composicao
  (`100% POLIESTER`) e de cor (`VJA`) — **nao sao produtos** e ficam de fora;
- `Fat_Itens_Pedido` **nao tem** `Nr_Nota`: a juncao e por `(Empresa, Pedido)`.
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

# Clientes + ultima nota de saida emitida + produtos dessa nota.
# Uma linha por (cliente, produto); clientes sem faturamento vem com uma linha
# unica e colunas de nota nulas. Retorno tipico: ~1.700 linhas.
SQL_CLIENTES_COM_FATURAMENTO = """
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
    c.Bairro_Cliente as bairro,
    c.Cep_Cliente as cep,
    c.Numero_Cliente as numero,
    c.Complemento_Cliente as complemento,
    c.DDD2_Cliente as ddd2,
    c.Fone2_Cliente as fone2,
    c.whatsapp as whatsapp,
    c.Contato1_Cliente as contato,
    c.Ramo_Cliente as ramo,
    c.Email_Fatura as email_fatura,
    coalesce(nullif(ltrim(rtrim(c.Insc_Estadual)), ''), c.RG_ou_Inscricao_Cliente) as insc_estadual,
    c.Inscricao_Municipal as inscricao_municipal,
    c.Site_Internet_Cliente as site,
    c.Tipo_Entidade as tipo_entidade,
    c.Inativo as inativo,
    c.Cliente_Bloqueado as bloqueado,
    u.Data_Emissao as data_emissao,
    u.Nr_Nota as nr_nota,
    u.Vr_Nota as vr_nota,
    i.Cod_Produto as cod_produto,
    max(i.Des_Produto) as des_produto
from dbo.Clientes_Principal c
left join (
    select
        p.Cliente,
        p.Empresa,
        p.Pedido,
        p.Data_Emissao,
        p.Nr_Nota,
        p.Vr_Nota,
        row_number() over (
            partition by p.Cliente
            order by p.Data_Emissao desc, p.Nr_Nota desc
        ) as rn
    from dbo.Fat_Pedido p
    where p.Flag_Emitido = '1'
      and p.Ent_Sai = 'S'
      and p.Nr_Nota <> ''
) u
    on u.Cliente = c.CGC_Cliente
   and u.rn = 1
left join dbo.Fat_Itens_Pedido i
    on i.Empresa = u.Empresa
   and i.Pedido = u.Pedido
   and i.Cod_Produto is not null
   and ltrim(rtrim(i.Cod_Produto)) <> ''
where {where}
group by
    c.Codigo_Cliente,
    c.Razao_Nome_Cliente,
    c.CGC_Cliente,
    c.EMail_Cliente,
    c.DDD1_Cliente,
    c.Fone1_Cliente,
    c.Endereco_Cliente,
    c.Cidade_Cliente,
    c.Estado_Cliente,
    c.Bairro_Cliente,
    c.Cep_Cliente,
    c.Numero_Cliente,
    c.Complemento_Cliente,
    c.DDD2_Cliente,
    c.Fone2_Cliente,
    c.whatsapp,
    c.Contato1_Cliente,
    c.Ramo_Cliente,
    c.Email_Fatura,
    c.Insc_Estadual,
    c.RG_ou_Inscricao_Cliente,
    c.Inscricao_Municipal,
    c.Site_Internet_Cliente,
    c.Tipo_Entidade,
    c.Inativo,
    c.Cliente_Bloqueado,
    u.Data_Emissao,
    u.Nr_Nota,
    u.Vr_Nota,
    i.Cod_Produto
order by c.Razao_Nome_Cliente, i.Cod_Produto
"""


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        valor = str(valor)
    limpo = valor.strip()
    return limpo or None


def _telefone(ddd: Any, fone: Any) -> str | None:
    """`DDD + numero` normalizado; `None` quando o numero nao tem nenhum digito."""
    numero = _texto(fone)
    if numero is None:
        return None
    # tira parenteses/pontuacao de borda e espacos repetidos: ") 3421-8083" -> "3421-8083"
    numero = " ".join(numero.strip(" \t()-.").split())
    if not any(ch.isdigit() for ch in numero):
        return None
    ddd_digitos = "".join(ch for ch in (_texto(ddd) or "") if ch.isdigit())
    if not ddd_digitos:
        return numero
    return f"{ddd_digitos} {numero}"


def _booleano_sn(valor: Any) -> bool | None:
    texto = _texto(valor)
    if texto is None:
        return None
    return texto.upper() == "S"


def _numero(valor: Any) -> float | None:
    if valor is None:
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        texto = _texto(valor)
        if texto is None:
            return None
        normalizado = texto.replace(".", "").replace(",", ".")
        try:
            return float(normalizado)
        except ValueError:
            return None


def _paginacao(total: int, pagina: int, por_pagina: int) -> dict[str, Any]:
    return {
        "total": total,
        "pagina": pagina,
        "por_pagina": por_pagina,
        "total_paginas": (total + por_pagina - 1) // por_pagina if por_pagina else 0,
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
        params.extend(
            [f"%{digitos or termo}%", f"%{digitos or termo}%", f"%{termo}%", f"%{termo}%"]
        )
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

    # `por_pagina = 0` (padrao) devolve todos os clientes: o importador do
    # dgbcomex precisa da carteira inteira para deduplicar antes de importar.
    linhas = erp.query(SQL_CLIENTES_COM_FATURAMENTO.format(where=where), tuple(params))

    # Agrupa por cliente (CNPJ): a query traz uma linha por produto da ultima nota.
    faturamento: dict[str, dict[str, Any]] = {}
    for linha in linhas:
        chave = _texto(linha.get("cgc")) or _texto(linha.get("codigo_cliente"))
        if not chave:
            continue
        registro = faturamento.setdefault(chave, {"data": None, "valor": None, "produtos": []})
        if linha.get("data_emissao") is not None:
            registro["data"] = linha.get("data_emissao")
            registro["valor"] = linha.get("vr_nota")
        codigo_produto = _texto(linha.get("cod_produto"))
        if not codigo_produto:
            continue
        descricao = _texto(linha.get("des_produto"))
        item = f"{codigo_produto}-{descricao}" if descricao else codigo_produto
        if item not in registro["produtos"]:
            registro["produtos"].append(item)

    # Uma entrada por cliente (na ordem alfabetica devolvida pelo SQL).
    clientes: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for linha in linhas:
        codigo = _texto(linha.get("codigo_cliente"))
        if not codigo or codigo in vistos:
            continue
        vistos.add(codigo)

        chave = _texto(linha.get("cgc")) or codigo
        registro = faturamento.get(chave, {"data": None, "valor": None, "produtos": []})
        cnpj = _texto(linha.get("cgc")) or codigo
        email = _texto(linha.get("email"))
        email_fatura = _texto(linha.get("email_fatura"))
        clientes.append(
            {
                "id": codigo,
                "codigo_cliente": codigo,
                "nome": _texto(linha.get("razao_social")),
                "razao_social": _texto(linha.get("razao_social")),
                "cnpj": cnpj,
                "cnpj_cpf": cnpj,
                "email": email,
                # Email_Fatura e uma flag (S/N): so replica o email quando marcada.
                "email_nf": email if email_fatura and email_fatura.upper() == "S" else None,
                "telefone": _telefone(linha.get("ddd1"), linha.get("fone1")),
                "celular": _telefone(linha.get("ddd2"), linha.get("fone2"))
                or _texto(linha.get("whatsapp")),
                "contato": _texto(linha.get("contato")),
                "segmento": _texto(linha.get("ramo")),
                "endereco": _texto(linha.get("endereco")),
                "bairro": _texto(linha.get("bairro")),
                "cep": _texto(linha.get("cep")),
                "numero": _texto(linha.get("numero")),
                "complemento": _texto(linha.get("complemento")),
                "cidade": _texto(linha.get("cidade")),
                "uf": _texto(linha.get("uf")),
                "inscricao_estadual": _texto(linha.get("insc_estadual")),
                "inscricao_municipal": _texto(linha.get("inscricao_municipal")),
                "site": _texto(linha.get("site")),
                "insc_estadual": _texto(linha.get("insc_estadual")),
                "tipo_entidade": _texto(linha.get("tipo_entidade")),
                "inativo": _booleano_sn(linha.get("inativo")),
                "bloqueado": _booleano_sn(linha.get("bloqueado")),
                "ultimo_faturamento": registro["data"],
                "valor_total_faturamento": _numero(registro["valor"]),
                "produtos_ultimo_faturamento": (
                    ", ".join(registro["produtos"]) if registro["produtos"] else None
                ),
            }
        )

    total = len(clientes)
    if por_pagina > 0:
        inicio = (pagina - 1) * por_pagina
        itens = clientes[inicio : inicio + por_pagina]
    else:
        itens = clientes

    return {
        "paginacao": _paginacao(total, pagina, por_pagina or total),
        "itens": itens,
    }
