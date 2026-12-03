import { NextRequest, NextResponse } from "next/server"
import { requireAuth } from "@/lib/auth"
import { ErroErp, requisitarErp } from "@/lib/erp/cliente"
import type { ClienteErp } from "@/lib/erp/tipos"

export const dynamic = "force-dynamic"

export async function GET(req: NextRequest) {
  try {
    const auth = await requireAuth()
    if (auth instanceof NextResponse) return auth

    const params = req.nextUrl.searchParams
    const busca = params.get("busca")?.trim() || ""
    const pagina = Math.max(1, parseInt(params.get("pagina") || "1"))
    const porPagina = Math.min(500, Math.max(1, parseInt(params.get("porPagina") || "50")))

    const query = new URLSearchParams()
    if (busca) query.set("busca", busca)
    query.set("pagina", String(pagina))
    query.set("por_pagina", String(porPagina))

    const dados = await requisitarErp<{ itens: ClienteErp; total: number }>(
      `/crm/clientes?${query.toString()}`
    )

    return NextResponse.json(dados)
  } catch (error) {
    console.error("[GET /api/crm/erp/clientes]", error)
    if (error instanceof ErroErp) {
      return NextResponse.json({ error: error.message }, { status: error.status })
    }
    return NextResponse.json({ error: "Erro interno do servidor" }, { status: 500 })
  }
}