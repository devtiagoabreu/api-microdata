# Clientes + último faturamento (importação no CRM dgbcomex)

Referência técnica do endpoint `GET /crm/clientes` da api-microdata, que alimenta o modal
**"Importar via API"** de `/comercial/clientes` no dgbcomex.

> Tudo aqui foi **validado contra o ERP de produção** (leitura) em 08/12/2026. Os números citados
> são do banco real, não estimativas.

---

## 1. Contrato do endpoint

| Item | Valor |
|------|-------|
| Rota | `GET /crm/clientes` |
| Auth | `Bearer <JWT>` com escopo `faturamento:leitura` |
| Query params | `busca` (CNPJ/código/razão social/cidade), `pagina` (≥1), `por_pagina` |
| Paginação | `por_pagina = 0` (**padrão**) devolve **todos** os clientes; `> 0` pagina em memória |
| Arquivo | `app/src/api/routers/clientes.py` |

Retorno:

```json
{
  "paginacao": { "total": 1394, "pagina": 1, "por_pagina": 1394, "total_paginas": 1 },
  "itens": [
    {
      "id": "00.007.940/0001-02",
      "codigo_cliente": "00.007.940/0001-02",
      "nome": "TALENTU S MOVEIS LTDA",
      "cnpj": "00.007.940/0001-02",
      "ultimo_faturamento": "2025-01-23 00:00:00",
      "valor_total_faturamento": 7349.19,
      "produtos_ultimo_faturamento": "000019-VELUDO JAGUAR"
    }
  ]
}
```

**Garantia do contrato: exatamente 1 item por cliente.** Os produtos do último faturamento vêm
agregados em uma única string `codigo-descricao, codigo-descricao`.

Números atuais do ERP:

| Métrica | Valor |
|---------|------:|
| Clientes (`Tipo_Entidade in ('C','A')`) | 1.394 |
| Clientes com faturamento de saída | 1.156 |
| Linhas devolvidas pela query base | ~1.700 (1,4 produto/cliente) |
| Payload JSON completo | ~800 KB |
| Itens de `Fat_Itens_Pedido` sem `Cod_Produto` | 64.389 de 100.495 |

---

## 2. Tabelas e colunas usadas

Todas no schema **`dbo`** (o ERP inteiro — 5.003 tabelas — está em `dbo`; ver `docs/estudo/27`).

### `dbo.Clientes_Principal` — cadastro (cliente e fornecedor na mesma tabela)

| Coluna | Uso |
|--------|-----|
| `Codigo_Cliente` | chave devolvida como `codigo_cliente`/`id` |
| `Razao_Nome_Cliente` | `nome`/`razao_social` |
| `CGC_Cliente` | `cnpj` — é a **chave de ligação com o faturamento** |
| `EMail_Cliente`, `DDD1_Cliente`, `Fone1_Cliente` | contato |
| `Endereco_Cliente`, `Cidade_Cliente`, `Estado_Cliente` | endereço |
| `Insc_Estadual`, `Tipo_Entidade`, `Inativo`, `Cliente_Bloqueado` | cadastro/filtros |
| Filtro fixo | `Tipo_Entidade in ('C','A')` (cliente/ambos; exclui fornecedor puro) |

### `dbo.Fat_Pedido` — cabeçalho da NF (12.653 registros)

| Coluna | Uso |
|--------|-----|
| `Empresa`, `Pedido` | **PK** (`Pedido char(6)`, numeração própria do faturamento) |
| `Cliente` | **CNPJ** do cliente (não é o `Codigo_Cliente` interno) |
| `Data_Emissao` | data do faturamento |
| `Nr_Nota`, `Serie` | número da nota |
| `Vr_Nota` | **valor total** da nota |
| `Flag_Emitido` | `'1'` = NF emitida → filtro obrigatório |
| `Ent_Sai` | `'S'` = saída (venda); `'E'` = devolução |
| `Nr_Nota <> ''` | descarta faturamento sem nota gerada |

### `dbo.Fat_Itens_Pedido` — itens faturados (100.495 registros)

| Coluna | Uso |
|--------|-----|
| `Empresa`, `Pedido`, `Item` | **PK** — a junção com `Fat_Pedido` é por `(Empresa, Pedido)` |
| `Cod_Produto` | código do produto (char(6)); **vazio em 64% das linhas** |
| `Des_Produto` | descrição |
| `Base_Calc` | `'-'` = linha sem base de cálculo (não é venda) |

---

## 3. Regras de negócio (as armadilhas)

### 3.1 `Fat_Pedido.Cliente` é o CNPJ, não o código

A ligação correta é:

```sql
on fat.Cliente = c.CGC_Cliente
```

Neste ERP `Codigo_Cliente` e `CGC_Cliente` são **idênticos** (verificado: 0 divergências em 1.394
clientes), então na prática os dois funcionam — mas o vínculo documentado é `CGC_Cliente`
(`Codigo_Cliente` é conceito de cadastro, `Cliente` no faturamento é documento fiscal).
Não existe `Fat_Itens_Pedido.Nr_Nota`: **jamais junte os itens por número de nota**.

### 3.2 Cada produto gera 3 linhas em `Fat_Itens_Pedido`

A tabela mistura, para o mesmo produto, linhas de **produto**, **composição** e **cor**:

| `Item` | `Cod_Produto` | `Des_Produto` |
|-------:|---------------|----------------|
| 1 | `000019` | `VELUDO JAGUAR` |
| 2 | *(vazio)* | `100% POLIESTER` |
| 3 | *(vazio)* | `VJA` |

Filtrar `Cod_Produto is not null and ltrim(rtrim(Cod_Produto)) <> ''` remove composição e cor.
(É o que explica as "3 linhas por produto" ao olhar o SELECT cru.)

### 3.3 Última nota por cliente = `ROW_NUMBER()`

`Fat_Pedido` tem todo o histórico. Para pegar só o último faturamento de cada cliente:

```sql
row_number() over (
    partition by p.Cliente
    order by p.Data_Emissao desc, p.Nr_Nota desc
) as rn
```

e filtrar `rn = 1` no join. **Não** use `TOP N` com `ORDER BY Cliente`: o corte é alfabético e os
clientes do fim da lista ficam sem faturamento.

### 3.4 Agregação dos produtos: `GROUP BY` no SQL, string no Python

O SQL devolve **uma linha por (cliente, produto)** e o Python junta com `", "`. Evitar
`FOR XML PATH` / `STRING_AGG` / `OUTER APPLY` neste ERP: já deram erro/500 e não são necessários —
o volume é pequeno (~1.700 linhas).

---

## 4. SQL de referência (validado)

```sql
select
    c.Codigo_Cliente as codigo_cliente,
    c.Razao_Nome_Cliente as razao_social,
    c.CGC_Cliente as cgc,
    u.Data_Emissao as data_emissao,
    u.Nr_Nota as nr_nota,
    u.Vr_Nota as vr_nota,
    i.Cod_Produto as cod_produto,
    max(i.Des_Produto) as des_produto
from dbo.Clientes_Principal c
left join (
    select
        p.Cliente, p.Empresa, p.Pedido, p.Data_Emissao, p.Nr_Nota, p.Vr_Nota,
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
where c.Tipo_Entidade in ('C', 'A')
group by
    c.Codigo_Cliente, c.Razao_Nome_Cliente, c.CGC_Cliente,
    u.Data_Emissao, u.Nr_Nota, u.Vr_Nota, i.Cod_Produto
order by c.Razao_Nome_Cliente, i.Cod_Produto
```

O `where` de busca (`busca`) e o `group by` completo do arquivo ficam em
`app/src/api/routers/clientes.py` (`SQL_CLIENTES_COM_FATURAMENTO`).

---

## 5. Como validar sem DBeaver (e sem reiniciar a API)

O `src/db/erp.py` já tem credenciais no `.env` do `app/`, e `erp.query()` bloqueia qualquer coisa
que não comece com `SELECT`/`WITH` (ou procedure whitelistada). Rode de `M:\dev\api-microdata\app`:

```python
# _tmp_check.py (script descartável; apagar depois)
from src.db import erp

SQL = "select top 5 c.Codigo_Cliente, c.CGC_Cliente from dbo.Clientes_Principal c"
for linha in erp.query(SQL, ()):
    print(linha)
```

```powershell
cd M:\dev\api-microdata\app
python _tmp_check.py
```

Para validar o endpoint completo (sem HTTP, sem restart):

```python
from src.api.routers.clientes import listar_clientes
resposta = listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)
print(resposta["paginacao"], len(resposta["itens"]))
print(resposta["itens"][0])
```

Isso é o caminho recomendado para desenvolver qualquer consulta nova ao ERP: **valide no Python
primeiro**, depois exponha no router. Evita o ciclo "commit → reiniciar serviço → testar no app".

Requisitos locais: `python` com `pyodbc` + ODBC Driver 18 for SQL Server, e o `.env` do `app/`
com `DB_SERVER`/`DB_DATABASE`/`DB_USERNAME`/`DB_PASSWORD`.

---

## 6. Consumo no dgbcomex

| Peça | Caminho |
|------|---------|
| Proxy do teste de integração | `src/app/api/admin/integracoes/[id]/testar/route.ts` |
| Proxy de importação | `src/app/api/integracao/importar/route.ts` |
| Modal | `src/components/integracao/ImportarApiModal.tsx` |
| Página | `src/app/(dashboard)/comercial/clientes/page.tsx` |

No modal:

- colunas fixas, nesta ordem: **Nome**, **CNPJ**, **Últ. Faturamento**, **Valor Últ. Fat.**,
  **Produtos (últ. fat.)**, seguidas das demais;
- `id` e `codigo_cliente` são ocultados (`COLUNAS_OCULTAS`);
- `ultimo_faturamento` é exibido como `dd/mm/aaaa` e `valor_total_faturamento` como `R$`;
- filtros de inatividade: `+3` (3–6 meses), `+6` (6–12), `+12` (12–24), `+24` (>24) e `Limpar`;
  clientes **sem** faturamento nunca são escondidos pelo filtro.

---

## 7. Histórico de bugs (para não repetir)

| Sintoma | Causa | Correção |
|---------|-------|----------|
| 500 em toda chamada | `total` usado em `_paginacao()` mas nunca definido (`NameError`) | `total = len(clientes)` |
| Data/valor do faturamento vazios | ligação por código interno em vez de `CGC_Cliente` | join por `CGC_Cliente` |
| Produtos repetidos 3× / "100% POLIESTER", "VJA" | linhas de composição e cor em `Fat_Itens_Pedido` | filtrar `Cod_Produto <> ''` |
| `Invalid column name 'Nr_Nota'` | join dos itens por `i.Nr_Nota` (não existe nos itens) | join por `i.Empresa, i.Pedido` |
| Clientes do fim da lista sem faturamento | `TOP 50000` + `ORDER BY Cliente` truncando | `ROW_NUMBER()` por cliente |
| Múltiplas linhas por cliente no modal | retorno sem deduplicação | 1 item por cliente no Python |
