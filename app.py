"""Liberação para inauguração — versão Streamlit.

Sobe a avaliação de acompanhamento de inauguração (PDF exportado do Sults),
mostra a nota e se a unidade pode inaugurar, e lista as tarefas em aberto ou
em andamento do relatório "Projeto de Implantação" (PDF exportado do Sults).
As avaliações salvas ficam num arquivo SQLite ao lado do app, e cada uma vira um
PDF enviado para a pasta "Aprovações unidades" do SharePoint do Pré-Op
(quando as credenciais estão em st.secrets["sharepoint"]).
"""
import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import requests
import streamlit as st
from fpdf import FPDF
from PIL import Image, ImageOps
from pypdf import PdfReader

META = 90
DB = Path(__file__).with_name("avaliacoes.db")
# Logo oficial, no repositório ao lado do app.py
LOGO = Path(__file__).with_name("trigo_logo.webp")


def carregar_logo():
    """Abre a logo (webp, png ou jpg), põe sobre fundo branco e corta as margens vazias."""
    if not LOGO.exists():
        return None
    try:
        im = Image.open(LOGO).convert("RGBA")
        fundo = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(fundo, im).convert("RGB")
        cinza = ImageOps.invert(im.convert("L")).point(lambda p: 255 if p > 20 else 0)
        caixa = cinza.getbbox()
        return im.crop(caixa) if caixa else im
    except Exception:
        return None
# Pasta "Aprovações unidades" (site PREOP, Documentos Compartilhados)
DRIVE_ID = "b!bLuNZ_eYxUKq-yoS5kcHSmzbrm-brzlNsRls-VU8LEUmUGC7MuleTLXe8AKYg0_H"
PASTA_ID = "01XZVRD7VVA6Q2OB4QEFDZL23KPW2ZU6YB"


# ---------------- Leitura dos PDFs ----------------
def texto_pdf(arquivo) -> str:
    leitor = PdfReader(arquivo)
    texto = " ".join(p.extract_text() or "" for p in leitor.pages)
    return re.sub(r"\s+", " ", re.sub(r"[\uE000-\uF8FF]", " ", texto)).strip()


def num(s):
    return None if s in (None, "-") else float(s.replace(",", "."))


def ler_avaliacao(t: str) -> dict:
    """Relatório da avaliação aplicada ("Nota Final - X de Y")."""
    if "acompanhamento de inaugura" not in t[:400].lower():
        raise ValueError("Esta página aceita só a avaliação de acompanhamento de inauguração.")
    if not re.search(r"Nota Final", t, re.I):
        if re.search(r"Resposta:\s*\(obrigat", t, re.I):
            raise ValueError("Este PDF é o modelo em branco. Suba o relatório da avaliação aplicada (com \"Nota Final\").")
        raise ValueError("Não achei a nota final neste PDF.")
    r = {"perguntas": []}
    m = re.search(r"Nota Final\s*-\s*([\d.,]+)\s*de\s*([\d.,]+)", t, re.I)
    if not m:
        raise ValueError("Não consegui ler a nota deste PDF.")
    r["nota"], r["max"] = num(m[1]), num(m[2])
    m = re.search(r"Aplicado por\s+(.*?)\s+Unidade\s", t)
    r["aplicador"] = m[1].strip() if m else ""
    m = re.search(r"Unidade\s+(.*?)\s+(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})", t)
    r["unidade"] = m[1].strip() if m else ""
    r["cnpj"] = re.sub(r"\D", "", m[2]) if m else ""
    m = re.search(r"In[ií]cio\s+(\d{2}/\d{2}/\d{4})", t)
    r["data"] = m[1] if m else ""
    padrao = re.compile(
        r"(\d+\.\d+)\s-\s(.+?)(?:\sComent[aá]rio:\s(.+?))?\s([\d.,]+|-)\s*/\s*([\d.,]+|-)\s+Pontos\s*(.*?)(?=\s\d+\.\d+\s-\s|\sSe[cç][aã]o\s*:|$)")
    for q in padrao.finditer(t):
        r["perguntas"].append({"id": q[1], "got": num(q[4]), "max": num(q[5])})
    soma = sum(q["got"] or 0 for q in r["perguntas"])
    r["zerada"] = r["nota"] == 0 and soma > 0
    r["pct"] = r["nota"] / r["max"] * 100 if r["max"] else 0
    r["ok"] = r["pct"] >= META and not r["zerada"]
    return r


def ler_projeto(t: str) -> dict:
    """Relatório "Projeto de Implantação": tarefas e situação."""
    m = re.search(r"Projeto de Implanta[cç][aã]o\s+Projeto\s+(.*?)\s+\d+ de \d+ Tarefas", t)
    nome = m[1].strip() if m else ""
    padrao = re.compile(
        r"Tarefa (F\d+)-(T\d+) - (.*?)\s+Respons[aá]vel\s*(.*?)\s*In[ií]cio (\d{2}/\d{2}/\d{4}) "
        r"Previs[aã]o (\d{2}/\d{2}/\d{4}) Situa[cç][aã]o (Em andamento|\S+)")
    tarefas = [{"nome": x[3].strip(), "situacao": x[7]} for x in padrao.finditer(t)]
    if not tarefas:
        raise ValueError('Não achei tarefas neste PDF. Use o relatório "Projeto de Implantação" exportado do Sults.')
    abertas = [x["nome"] for x in tarefas
               if not re.match(r"conclu", x["situacao"], re.I) and not re.match(r"aguard", x["situacao"], re.I)]
    return {"nome": nome, "total": len(tarefas), "pendencias": abertas}


# ---------------- Banco ----------------
def con():
    c = sqlite3.connect(DB)
    c.execute("""create table if not exists avaliacoes (
        id text primary key, unidade text, cnpj text, data text, aplicador text,
        nota real, max real, pct real, ok int, zerada int,
        projeto text, pendencias text, criado real)""")
    return c


def salvar(av: dict, proj: dict | None) -> str:
    data = "".join(reversed(av["data"].split("/"))) or str(int(time.time()))
    id_ = f"av-{av['cnpj'] or 'x'}-{data}"
    with con() as c:
        c.execute("insert or replace into avaliacoes values (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            id_, av["unidade"], av["cnpj"], av["data"], av["aplicador"], av["nota"], av["max"],
            av["pct"], int(av["ok"]), int(av["zerada"]),
            proj["nome"] if proj else None,
            json.dumps(proj["pendencias"], ensure_ascii=False) if proj else None, time.time()))
    return id_


def lista():
    with con() as c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute("select * from avaliacoes order by criado desc limit 200")]


def busca(id_):
    with con() as c:
        c.row_factory = sqlite3.Row
        r = c.execute("select * from avaliacoes where id=?", (id_,)).fetchone()
        return dict(r) if r else None


# ---------------- PDF ----------------
def _t(s) -> str:
    """Texto seguro para a fonte padrão do PDF (Latin-1)."""
    return str(s or "").replace("\u2013", "-").replace("\u2014", "-").encode("latin-1", "replace").decode("latin-1")


def gerar_pdf(v: dict, pendencias, projeto) -> bytes:
    ok = bool(v["ok"]) and not v["zerada"]
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_page()
    pdf.set_fill_color(0, 168, 107)
    pdf.rect(0, 0, 210, 6, "F")
    pdf.set_y(16)
    logo = carregar_logo()
    if logo:
        larg = 38
        pdf.image(logo, x=pdf.w - pdf.r_margin - larg, y=14, w=larg)
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 9, _t("Liberação para inauguração"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 12)
    pdf.multi_cell(0, 6, _t(v["unidade"]), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 36)
    pdf.set_text_color(*((0, 128, 79) if ok else (176, 32, 77)))
    pdf.cell(55, 16, _t(pct_txt(v["pct"])))
    pdf.set_font("Helvetica", "B", 14)
    verd = ("Avaliação zerada no Sults: não pode inaugurar" if v["zerada"]
            else "Pode inaugurar pelo checklist" if ok else "Não atinge os 90% para inaugurar")
    pdf.cell(0, 16, _t(verd), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "", 10)
    for k, x in [("Nota", f'{v["nota"]:g} de {v["max"]:g} (meta {META}%)'), ("Data da avaliação", v["data"]),
                 ("Aplicado por", v["aplicador"]), ("CNPJ", v["cnpj"]), ("Projeto", projeto or "-")]:
        pdf.set_font("Helvetica", "B", 10); pdf.cell(38, 6, _t(k))
        pdf.set_font("Helvetica", "", 10); pdf.cell(0, 6, _t(x), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)
    pdf.set_font("Helvetica", "B", 13)
    n = "" if pendencias is None else f" ({len(pendencias)})"
    pdf.cell(0, 8, _t("Pendências em aberto no Sults" + n), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    if pendencias is None:
        pdf.cell(0, 6, _t("Relatório do projeto não carregado."), new_x="LMARGIN", new_y="NEXT")
    elif not pendencias:
        pdf.cell(0, 6, _t("Nenhuma tarefa em aberto."), new_x="LMARGIN", new_y="NEXT")
    for p in pendencias or []:
        pdf.multi_cell(0, 6, _t("- " + p), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(110, 114, 111)
    pdf.cell(0, 5, _t("Gerado em " + datetime.now().strftime("%d/%m/%Y %H:%M")))
    return bytes(pdf.output())


def nome_pdf(v: dict) -> str:
    d = "-".join(reversed(v["data"].split("/"))) if v["data"] else datetime.now().strftime("%Y-%m-%d")
    u = re.sub(r"[^\w\s-]", "", v["unidade"] or "Unidade").strip()[:60]
    return f"Inauguracao - {u} - {d}.pdf"


# ---------------- SharePoint ----------------
def sharepoint_ok() -> bool:
    try:
        sp = st.secrets["sharepoint"]
        return all(sp.get(k) for k in ("tenant_id", "client_id", "client_secret"))
    except Exception:
        return False


def enviar_sharepoint(nome: str, dados: bytes) -> str:
    sp = st.secrets["sharepoint"]
    tok = requests.post(
        f"https://login.microsoftonline.com/{sp['tenant_id']}/oauth2/v2.0/token",
        data={"grant_type": "client_credentials", "client_id": sp["client_id"],
              "client_secret": sp["client_secret"], "scope": "https://graph.microsoft.com/.default"},
        timeout=20)
    tok.raise_for_status()
    url = (f"https://graph.microsoft.com/v1.0/drives/{sp.get('drive_id', DRIVE_ID)}/items/"
           f"{sp.get('pasta_id', PASTA_ID)}:/{requests.utils.quote(nome)}:/content")
    r = requests.put(url, data=dados, timeout=60,
                     headers={"Authorization": "Bearer " + tok.json()["access_token"], "Content-Type": "application/pdf"})
    if r.status_code >= 300:
        raise RuntimeError(f"SharePoint recusou o envio ({r.status_code}): {r.text[:200]}")
    return r.json().get("webUrl", "")


def botoes_pdf(v: dict, pendencias, projeto, chave: str):
    dados, nome = gerar_pdf(v, pendencias, projeto), nome_pdf(v)
    c1, c2 = st.columns(2)
    c1.download_button("Baixar PDF", dados, file_name=nome, mime="application/pdf", key="dl" + chave, use_container_width=True)
    if sharepoint_ok() and c2.button("Enviar PDF ao SharePoint", key="sp" + chave, use_container_width=True):
        try:
            link = enviar_sharepoint(nome, dados)
            st.success(f"PDF salvo em Aprovações unidades: {nome}" + (f" ([abrir]({link}))" if link else ""))
        except Exception as e:
            st.error(f"Não consegui enviar ao SharePoint: {e}")


# ---------------- Tela ----------------
st.set_page_config(page_title="Liberação para inauguração", page_icon="✅", layout="wide")
st.markdown("""<style>
.pct{font-size:64px;font-weight:700;line-height:1;color:#00804f}.pct.no{color:#b0204d}
.verd{font-size:22px;font-weight:700}.verd.no{color:#b0204d}
.meta{color:#6b726f;font-size:15px}.meta b{color:inherit}
</style>""", unsafe_allow_html=True)


def pct_txt(p):
    return f"{p:.1f}%".replace(".", ",")


def resultado(v: dict, pendencias, projeto, quando=None):
    ok = bool(v["ok"]) and not v["zerada"]
    c1, c2 = st.columns([1, 3])
    c1.markdown(f'<div class="pct{"" if ok else " no"}">{pct_txt(v["pct"])}</div>', unsafe_allow_html=True)
    verd = ("Avaliação zerada no Sults: não pode inaugurar" if v["zerada"]
            else "Pode inaugurar pelo checklist" if ok else "Não atinge os 90% para inaugurar")
    c2.markdown(f'<div class="verd{"" if ok else " no"}">{verd}</div>', unsafe_allow_html=True)
    c2.progress(min(1.0, v["pct"] / 100))
    c2.caption(f'Nota {v["nota"]:g} de {v["max"]:g} · Aplicado por {v["aplicador"]} · {v["data"]} · CNPJ {v["cnpj"]}')
    st.subheader("Pendências em aberto no Sults")
    if pendencias is None:
        st.info("Pendências não carregadas.")
    else:
        st.caption(f"{len(pendencias)} tarefas" + (f" · {projeto}" if projeto else "") + (f" · posição de {quando}" if quando else ""))
        if pendencias:
            cols = st.columns(2)
            for i, n in enumerate(pendencias):
                cols[i % 2].markdown(f"- {n}")
        else:
            st.success("Nenhuma tarefa em aberto.")


ver = st.query_params.get("av")
if ver:
    v = busca(ver)
    if st.button("← Todas as unidades"):
        st.query_params.clear()
        st.rerun()
    if st.session_state.get("erro_sp"):
        st.error("A avaliação foi salva, mas o PDF não foi para o SharePoint: " + st.session_state.pop("erro_sp"))
    if not v:
        st.error("Esta avaliação não existe mais.")
    else:
        st.title(v["unidade"] or "Unidade")
        pend = json.loads(v["pendencias"]) if v["pendencias"] else None
        resultado(v, pend, v["projeto"], datetime.fromtimestamp(v["criado"]).strftime("%d/%m/%Y %H:%M"))
        st.divider()
        botoes_pdf(v, pend, v["projeto"], v["id"])
    st.stop()

_logo = carregar_logo()
if _logo:
    st.image(_logo, width=160)
st.title("Liberação para inauguração")
st.caption("Suba a avaliação de acompanhamento de inauguração do Sults. A unidade precisa de 90% para inaugurar.")
esq, dir_ = st.columns([1.1, 1], gap="large")

with esq:
    st.subheader("Nova avaliação")
    f1 = st.file_uploader("1. Avaliação de inauguração (PDF com \"Nota Final\")", type="pdf")
    f2 = st.file_uploader("2. Relatório \"Projeto de Implantação\" (PDF)", type="pdf")
    av = proj = None
    if f1:
        try:
            av = ler_avaliacao(texto_pdf(f1))
        except Exception as e:
            st.error(str(e))
    if f2:
        try:
            proj = ler_projeto(texto_pdf(f2))
        except Exception as e:
            st.error(str(e))
    if av:
        st.divider()
        st.markdown(f"### {av['unidade']}")
        resultado(av, proj["pendencias"] if proj else None, proj["nome"] if proj else None)
        rotulo = "Salvar avaliação e enviar PDF ao SharePoint" if sharepoint_ok() else "Salvar avaliação"
        if st.button(rotulo, type="primary"):
            id_ = salvar(av, proj)
            if sharepoint_ok():
                try:
                    pend = proj["pendencias"] if proj else None
                    enviar_sharepoint(nome_pdf(av), gerar_pdf(av, pend, proj["nome"] if proj else None))
                    st.toast("PDF salvo na pasta Aprovações unidades")
                except Exception as e:
                    st.session_state["erro_sp"] = str(e)
            st.query_params["av"] = id_
            st.rerun()
        if not sharepoint_ok():
            st.caption("Para enviar o PDF direto à pasta Aprovações unidades, configure o acesso ao SharePoint (veja o README).")

with dir_:
    st.subheader("Unidades avaliadas")
    itens = lista()
    if not itens:
        st.info("Nenhuma unidade salva ainda.")
    for v in itens:
        ok = bool(v["ok"]) and not v["zerada"]
        n = len(json.loads(v["pendencias"])) if v["pendencias"] else None
        rotulo = (f"{v['unidade']} — {pct_txt(v['pct'])} {'✓' if ok else '✗'} · {v['data']}"
                  + (f" · {n} pendências" if n is not None else ""))
        if st.button(rotulo, key=v["id"], use_container_width=True):
            st.query_params["av"] = v["id"]
            st.rerun()
