import { NextRequest, NextResponse } from "next/server"
import { requireAuth } from "@/lib/auth"
import { ErroErp, requisitarErp } from "@/lib/erp/cliente"
import type { RepresentanteErp } from "@/lib/erp/tipos"

export const dynamic = "force-dynamic"

export async function GET(req: NextRequest) {
  try {
    const auth = await requireAuth()
    if (auth instanceof NextResponse) return auth

    const params = req.nextUrl.searchParams
    const busca = params.get("busca")?.trim() || ""
    const pagina = Math.max(1, parseInt(params.get("pagina") || "1"))
    const porPagina = Math.min(200, Math.max(1, parseInt(params.get("porPagina") || "20")))

    const query = new URLSearchParams()
    if (busca) query.set("busca", busca)
    query.set("pagina", String(pagina))
    query.set("por_pagina", String(porPagina))

    const dados = await requisitarErp<{ itens: RepresentanteErp; total: number }>(
      `/crm/representantes?${query.toString()}`
    )

    return NextResponse.json(dados)
  } catch (error) {
    console.error("[GET /api/crm/erp/representantes]", error)
    if (error instanceof ErroErp) {
      return NextResponse.json({ error: error.message }, { status: error.status })
    }
    return NextResponse.json({ error: "Erro interno do servidor" }, { status: 500 })
  }
}