"""
Servidor local (FastAPI). Roda em http://127.0.0.1:8000
Interface web para operar o sistema de convocação.
"""
import tempfile, os, json, secrets
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from . import db, importador, motor, modelo, edital
from .remanejamento import (seed_regras, get_ordem_completa, salvar_ordem,
                            modalidades_disponiveis)
from fastapi.responses import Response

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Convoca — Controle de Chamadas do Processo Seletivo")

# ------- Autenticação (usuários + admin fixo) --------------------------------
# O ADMIN FIXO vem sempre das variáveis de ambiente e não pode ser apagado nem
# desativado pela tela de usuários. É a garantia contra lockout: mesmo que o
# banco perca os usuários, dá para entrar com ele. Os demais usuários ficam no
# banco (tabela usuario), com senha guardada apenas como hash.
#   CONVOCA_ADMIN_USER  (padrão 'admin')
#   CONVOCA_ADMIN_SENHA (padrão de desenvolvimento; TROCAR no Render)
ADMIN_USER = os.environ.get("CONVOCA_ADMIN_USER", "admin").strip()
ADMIN_SENHA = os.environ.get("CONVOCA_ADMIN_SENHA",
                             os.environ.get("CONVOCA_SENHA", "trocar-esta-senha"))
# Chave para assinar o cookie de sessão. No Render, defina CONVOCA_SECRET;
# se não houver, geramos uma aleatória a cada início.
SECRET = os.environ.get("CONVOCA_SECRET", secrets.token_hex(32))

# Caminhos liberados sem login
_LIBERADOS = ("/login", "/static", "/favicon.ico")


def _ip(request: Request):
    return request.client.host if request.client else None


def autenticar(username, senha):
    """Valida credenciais. Retorna dict {username, perfil, nome} ou None.

    Checa primeiro o admin fixo (env); depois a tabela de usuários (só ativos).
    """
    username = (username or "").strip()
    if not username:
        return None
    # admin fixo (env) — comparação em tempo constante
    if (username.lower() == ADMIN_USER.lower()
            and secrets.compare_digest(senha or "", ADMIN_SENHA)):
        return {"username": ADMIN_USER, "perfil": "admin", "nome": "Administrador"}
    # usuários do banco
    u = db.buscar_usuario(username)
    if u and u.get("ativo") and db.verificar_senha(senha or "", u["senha_hash"]):
        return {"username": u["username"], "perfil": u["perfil"], "nome": u.get("nome")}
    return None


def usuario_atual(request: Request):
    """Dados do usuário logado a partir da sessão (ou None)."""
    u = request.session.get("usuario")
    return u if isinstance(u, dict) else None


def eh_admin(request: Request):
    u = usuario_atual(request)
    return bool(u and u.get("perfil") == "admin")


def exigir_admin(request: Request):
    """Levanta 403 se o usuário logado não for admin. Use nas rotas destrutivas."""
    if not eh_admin(request):
        raise HTTPException(status_code=403,
                            detail="Ação restrita ao administrador.")


class AuthMiddleware(BaseHTTPMiddleware):
    """Exige login para tudo, exceto os caminhos liberados. Precisa ser adicionado
    ANTES do SessionMiddleware para que, na execução, rode DEPOIS dele (e assim
    request.session já exista)."""
    async def dispatch(self, request: Request, call_next):
        caminho = request.url.path
        u = request.session.get("usuario")
        if caminho.startswith(_LIBERADOS) or u:
            # define o autor da ação no motor (para o log registrar quem fez).
            # Vale para toda a vida desta requisição (contextvar).
            if isinstance(u, dict):
                motor.definir_autor(u.get("username"))
            return await call_next(request)
        if caminho.startswith("/api/"):
            return JSONResponse({"detail": "Não autenticado."}, status_code=401)
        return RedirectResponse(url="/login", status_code=303)


# ordem importa: AuthMiddleware adicionado primeiro (executa por dentro),
# SessionMiddleware por último (executa por fora, prepara request.session)
app.add_middleware(AuthMiddleware)
app.add_middleware(SessionMiddleware, secret_key=SECRET, max_age=60 * 60 * 12)

db.init_db()
seed_regras()

app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return (BASE / "templates" / "login.html").read_text(encoding="utf-8")


@app.post("/login")
async def login_submit(request: Request, usuario: str = Form(""), senha: str = Form(...)):
    dados = autenticar(usuario, senha)
    if dados:
        request.session["usuario"] = dados
        db.registrar_acesso(dados["username"], "LOGIN_OK", _ip(request))
        return RedirectResponse(url="/", status_code=303)
    # registra a tentativa falha (com o usuário tentado, se houver)
    db.registrar_acesso((usuario or "").strip() or None, "LOGIN_FALHA", _ip(request))
    return RedirectResponse(url="/login?erro=1", status_code=303)


@app.get("/logout")
def logout(request: Request):
    u = usuario_atual(request)
    if u:
        db.registrar_acesso(u["username"], "LOGOUT", _ip(request))
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


@app.get("/api/eu")
def eu(request: Request):
    """Quem sou eu: usado pelo front para mostrar o nome e esconder botões de admin."""
    u = usuario_atual(request)
    if not u:
        raise HTTPException(401)
    return {"username": u["username"], "nome": u.get("nome"), "perfil": u["perfil"]}


# --------- Gestão de usuários (somente admin) --------------------------------
@app.get("/api/usuarios")
def usuarios_listar(request: Request):
    exigir_admin(request)
    # o admin fixo (env) não fica no banco; mostramos ele no topo, marcado, para
    # o admin saber que ele existe (mas não dá para editá-lo/apagá-lo aqui).
    fixo = {"id": None, "username": ADMIN_USER, "nome": "Administrador (fixo)",
            "perfil": "admin", "ativo": 1, "fixo": True}
    return [fixo] + [{**u, "fixo": False} for u in db.listar_usuarios()]


@app.post("/api/usuarios")
def usuarios_criar(request: Request, username: str = Form(...), senha: str = Form(...),
                   nome: str = Form(""), perfil: str = Form("operador")):
    exigir_admin(request)
    if username.strip().lower() == ADMIN_USER.lower():
        raise HTTPException(status_code=400,
                            detail="Esse nome é reservado ao administrador fixo.")
    try:
        db.criar_usuario(username, nome, senha, perfil)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True}


@app.post("/api/usuarios/{user_id}")
def usuarios_atualizar(user_id: int, request: Request, nome: str = Form(None),
                       perfil: str = Form(None), ativo: str = Form(None),
                       senha: str = Form(None)):
    """Atualiza nome, perfil, ativo e/ou senha de um usuário do banco. Cada campo
    só é alterado se vier preenchido. Impede o admin de rebaixar/desativar a si
    mesmo (evita se trancar para fora da gestão)."""
    exigir_admin(request)
    eu_ = usuario_atual(request)
    alvo = next((u for u in db.listar_usuarios() if u["id"] == user_id), None)
    if not alvo:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    # trava: o admin logado não pode se auto-rebaixar nem se auto-desativar
    if eu_ and eu_["username"].lower() == alvo["username"].lower():
        if perfil is not None and perfil != "admin":
            raise HTTPException(status_code=400,
                                detail="Você não pode rebaixar o próprio perfil.")
        if ativo is not None and str(ativo) not in ("1", "true", "True"):
            raise HTTPException(status_code=400,
                                detail="Você não pode desativar a si mesmo.")
    ativo_val = None if ativo is None else str(ativo) in ("1", "true", "True")
    senha_val = (senha or "").strip() or None  # senha vazia = não troca
    try:
        db.atualizar_usuario(user_id, nome=nome, perfil=perfil,
                             ativo=ativo_val, senha=senha_val)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True}


# --------- Registro de acesso (auditoria, somente admin) ---------------------
@app.get("/api/acessos")
def acessos_listar(request: Request):
    exigir_admin(request)
    return db.listar_acessos()


@app.get("/", response_class=HTMLResponse)
def index():
    return (BASE / "templates" / "index.html").read_text(encoding="utf-8")


# --------- Processos / cursos -------------------------------------------------
@app.get("/api/processos")
def processos():
    conn = db.get_conn()
    rows = conn.execute("""SELECT p.*,
        (SELECT COUNT(*) FROM curso c WHERE c.processo_id=p.id) cursos
        FROM processo p ORDER BY p.id DESC""").fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/processos")
def criar_processo(request: Request, nome: str = Form(...)):
    exigir_admin(request)
    conn = db.get_conn()
    cur = conn.cursor()
    cur.execute("INSERT INTO processo (nome, criado_em) VALUES (?,?)", (nome, db.agora()))
    pid = cur.lastrowid
    conn.commit(); conn.close()
    return {"id": pid, "nome": nome}


@app.post("/api/processos/{pid}/excluir")
def excluir_processo(pid: int, request: Request):
    """Apaga o processo e TUDO que depende dele (cursos, candidatos, elegibilidade,
    vagas, chamadas, convocações, log). Operação irreversível. Apaga na ordem das
    tabelas filhas para a pai, para respeitar as chaves estrangeiras."""
    exigir_admin(request)
    conn = db.get_conn()
    cur = conn.cursor()
    proc = cur.execute("SELECT * FROM processo WHERE id=?", (pid,)).fetchone()
    if not proc:
        conn.close()
        raise HTTPException(status_code=404, detail="Processo não encontrado.")
    nome = proc["nome"]

    # ids de curso e candidato deste processo (para apagar as tabelas sem processo_id)
    curso_ids = [r["id"] for r in cur.execute(
        "SELECT id FROM curso WHERE processo_id=?", (pid,)).fetchall()]
    cand_ids = []
    if curso_ids:
        marks = ",".join("?" * len(curso_ids))
        cand_ids = [r["id"] for r in cur.execute(
            f"SELECT id FROM candidato WHERE curso_id IN ({marks})", curso_ids).fetchall()]

    # apaga filhas -> pai
    cur.execute("DELETE FROM convocacao WHERE chamada_id IN (SELECT id FROM chamada WHERE processo_id=?)", (pid,))
    cur.execute("DELETE FROM log_decisao WHERE processo_id=?", (pid,))
    cur.execute("DELETE FROM chamada WHERE processo_id=?", (pid,))
    if curso_ids:
        marks = ",".join("?" * len(curso_ids))
        cur.execute(f"DELETE FROM vaga WHERE curso_id IN ({marks})", curso_ids)
    if cand_ids:
        marks = ",".join("?" * len(cand_ids))
        cur.execute(f"DELETE FROM elegibilidade WHERE candidato_id IN ({marks})", cand_ids)
    cur.execute("DELETE FROM candidato WHERE curso_id IN (SELECT id FROM curso WHERE processo_id=?)", (pid,))
    cur.execute("DELETE FROM curso WHERE processo_id=?", (pid,))
    cur.execute("DELETE FROM processo WHERE id=?", (pid,))

    conn.commit(); conn.close()
    return {"ok": True, "nome": nome}


@app.post("/api/curso/{curso_id}/tipo")
def curso_tipo(curso_id: int, request: Request, tipo: str = Form("")):
    """Define o tipo do curso (Integrado | Subsequente | Superior) ou limpa (vazio).
    É apenas um rótulo para exibição e exportação ao sistema de formulários: não
    cria vagas nem altera a geração de chamadas. Qualquer usuário logado pode definir."""
    t = (tipo or "").strip()
    validos = {"", "Integrado", "Subsequente", "Superior"}
    if t not in validos:
        raise HTTPException(status_code=400,
                            detail="Tipo inválido. Use Integrado, Subsequente ou Superior.")
    conn = db.get_conn()
    cur = conn.cursor()
    curso = cur.execute("SELECT id FROM curso WHERE id=?", (curso_id,)).fetchone()
    if not curso:
        conn.close()
        raise HTTPException(status_code=404, detail="Curso não encontrado.")
    cur.execute("UPDATE curso SET tipo=? WHERE id=?", (t or None, curso_id))
    conn.commit(); conn.close()
    return {"ok": True, "tipo": t or None}


@app.get("/api/processos/{pid}/cursos")
def cursos(pid: int):
    conn = db.get_conn()
    rows = conn.execute("""SELECT c.*,
        (SELECT COUNT(*) FROM candidato ca WHERE ca.curso_id=c.id) candidatos,
        (SELECT COUNT(*) FROM vaga v WHERE v.curso_id=c.id) vagas,
        (SELECT COUNT(*) FROM convocacao cv
            JOIN chamada ch ON ch.id=cv.chamada_id AND ch.tipo='MATRICULA'
            JOIN candidato ca ON ca.id=cv.candidato_id
            WHERE ca.curso_id=c.id) tem_chamada
        FROM curso c WHERE c.processo_id=? ORDER BY c.nome""", (pid,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/curso/{curso_id}/excluir")
def excluir_curso(curso_id: int, request: Request):
    """Exclui um curso e seus candidatos/vagas. Só é permitido enquanto aquele
    curso ainda NÃO tem chamada de matrícula gerada (a hetero, sendo do processo
    inteiro, não bloqueia). Se já há chamada de matrícula com candidatos desse
    curso, a exclusão é recusada."""
    exigir_admin(request)
    conn = db.get_conn()
    cur = conn.cursor()
    curso = cur.execute("SELECT * FROM curso WHERE id=?", (curso_id,)).fetchone()
    if not curso:
        conn.close()
        raise HTTPException(status_code=404, detail="Curso não encontrado.")

    tem_chamada = cur.execute("""SELECT COUNT(*) n FROM convocacao cv
        JOIN chamada ch ON ch.id=cv.chamada_id AND ch.tipo='MATRICULA'
        JOIN candidato ca ON ca.id=cv.candidato_id
        WHERE ca.curso_id=?""", (curso_id,)).fetchone()["n"]
    if tem_chamada:
        conn.close()
        raise HTTPException(status_code=400, detail=
            "Não é possível excluir este curso porque ele já tem chamada de matrícula "
            "gerada. Exclua as chamadas de matrícula deste curso primeiro.")

    nome = curso["nome"]
    cand_ids = [r["id"] for r in cur.execute(
        "SELECT id FROM candidato WHERE curso_id=?", (curso_id,)).fetchall()]
    # apaga convocações de HETERO desses candidatos (não há de matrícula, já checado)
    if cand_ids:
        marks = ",".join("?" * len(cand_ids))
        cur.execute(f"DELETE FROM convocacao WHERE candidato_id IN ({marks})", cand_ids)
        cur.execute(f"DELETE FROM log_decisao WHERE candidato_id IN ({marks})", cand_ids)
        cur.execute(f"DELETE FROM elegibilidade WHERE candidato_id IN ({marks})", cand_ids)
    cur.execute("DELETE FROM vaga WHERE curso_id=?", (curso_id,))
    cur.execute("DELETE FROM candidato WHERE curso_id=?", (curso_id,))
    cur.execute("DELETE FROM curso WHERE id=?", (curso_id,))
    conn.commit(); conn.close()
    return {"ok": True, "nome": nome}


# --------- Modelo de importação (download) ------------------------------------
@app.get("/api/modelo-importacao")
def modelo_importacao():
    """Gera e devolve a planilha-modelo .xlsx para o usuário preencher.
    Gerada na hora a partir das modalidades atuais do sistema."""
    conteudo = modelo.gerar_modelo_bytes()
    return Response(
        content=conteudo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="modelo_importacao_convoca.xlsx"'},
    )


# --------- Importação ---------------------------------------------------------
@app.post("/api/processos/{pid}/importar")
async def importar_planilha(pid: int, arquivo: UploadFile = File(...),
                            curso_nome: str = Form(None)):
    suffix = Path(arquivo.filename).suffix or ".xlsx"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await arquivo.read())
        caminho = tmp.name
    try:
        prev = importador.previa(caminho)
        curso_ids, n, n_contato = importador.importar(caminho, pid, curso_nome=curso_nome or None)
        # deriva as vagas de cada curso importado (a 1ª chamada só depois da hetero)
        resumo_cursos = []
        for cid in curso_ids:
            motor.derivar_vagas(pid, cid)
            conn = db.get_conn()
            crow = conn.execute("SELECT nome FROM curso WHERE id=?", (cid,)).fetchone()
            ncand = conn.execute("SELECT COUNT(*) n FROM candidato WHERE curso_id=?", (cid,)).fetchone()["n"]
            nclass = conn.execute("SELECT COUNT(*) n FROM candidato WHERE curso_id=? AND UPPER(situacao_banca)='CLASSIFICADO'", (cid,)).fetchone()["n"]
            nesp = conn.execute("SELECT COUNT(*) n FROM candidato WHERE curso_id=? AND UPPER(situacao_banca) LIKE '%ESPERA%'", (cid,)).fetchone()["n"]
            conn.close()
            resumo_cursos.append({
                "curso": crow["nome"], "candidatos": ncand,
                "classificados": nclass, "lista_espera": nesp,
                "vagas": importador.vagas_por_modalidade(cid),
            })
        return {"importados": n, "contatos_atualizados": n_contato, "cursos": resumo_cursos}
    finally:
        os.unlink(caminho)


# --------- Heteroidentificação ------------------------------------------------
@app.post("/api/processos/{pid}/hetero/convocar")
def hetero_convocar(pid: int):
    try:
        return motor.convocar_hetero(pid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/processos/{pid}/hetero/excluir")
def hetero_excluir(pid: int, request: Request):
    exigir_admin(request)
    try:
        return motor.excluir_hetero(pid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/processos/{pid}/hetero/status")
def hetero_status(pid: int):
    """Diz se a hetero já foi convocada e se ela ainda pode ser refeita
    (só pode enquanto a 1ª chamada não foi gerada)."""
    conn = db.get_conn()
    convocada = conn.execute("""SELECT COUNT(*) n FROM chamada
                                WHERE processo_id=? AND tipo='HETERO'""",
                             (pid,)).fetchone()["n"] > 0
    tem_matricula = conn.execute("""SELECT COUNT(*) n FROM chamada
                                    WHERE processo_id=? AND tipo='MATRICULA'""",
                                 (pid,)).fetchone()["n"] > 0
    conn.close()
    return {"convocada": convocada, "pode_refazer": convocada and not tem_matricula}


@app.get("/api/processos/{pid}/hetero")
def hetero_listar(pid: int):
    conn = db.get_conn()
    rows = conn.execute("""
        SELECT cv.candidato_id, c.nome, c.inscricao,
               c.pos_lb_ppi, c.pos_li_ppi, c.pos_lb_q, c.pos_li_q,
               e.resultado_hetero, cu.nome curso_nome, c.curso_id, c.situacao_banca,
               cv.modalidade_convocacao tipo_verificacao,
               (SELECT COUNT(*) FROM chamada ch2
                  WHERE ch2.processo_id=? AND ch2.tipo='MATRICULA'
                  AND ch2.curso_id=c.curso_id) curso_tem_chamada
        FROM convocacao cv
        JOIN chamada ch ON ch.id=cv.chamada_id AND ch.tipo='HETERO'
        JOIN candidato c ON c.id=cv.candidato_id
        JOIN curso cu ON cu.id=c.curso_id
        JOIN elegibilidade e ON e.candidato_id=c.id
        WHERE ch.processo_id=? ORDER BY cu.nome, c.posicao_geral""", (pid, pid)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/hetero/{candidato_id}/resultado")
def hetero_resultado(candidato_id: int, resultado: str = Form(...)):
    try:
        motor.registrar_hetero(candidato_id, resultado)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# --------- Chamadas de matrícula ---------------------------------------------
@app.post("/api/processos/{pid}/cursos/{curso_id}/primeira-chamada")
def primeira_chamada(pid: int, curso_id: int):
    """Gera a 1ª chamada de um curso específico."""
    try:
        return motor.gerar_primeira_chamada(pid, curso_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/processos/{pid}/cursos/{curso_id}/chamada")
def nova_chamada(pid: int, curso_id: int):
    """Gera a próxima chamada de matrícula de um curso específico (de uma vez)."""
    try:
        return motor.gerar_chamada_matricula(pid, curso_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# --------- Chamada por consulta de interesse (2ª em diante) ------------------
@app.post("/api/processos/{pid}/cursos/{curso_id}/consulta/iniciar")
def consulta_iniciar(pid: int, curso_id: int):
    """Inicia a montagem de uma chamada pelo fluxo de consulta de interesse."""
    try:
        return motor.iniciar_montagem_chamada(pid, curso_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/consulta/{convocacao_id}/responder")
def consulta_responder(convocacao_id: int, resposta: str = Form(...),
                       termo_link: str = Form(None)):
    """resposta = INTERESSE | NAO_RESPONDEU | DESISTIU. termo_link opcional (desistência)."""
    try:
        return motor.consulta_responder(convocacao_id, resposta, termo_link)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/convocacao/{convocacao_id}/desistir-montagem")
def desistir_montagem(convocacao_id: int, termo_link: str = Form(None)):
    """Marca desistência de um convocado numa chamada EM MONTAGEM (inclusive a 1ª)
    e puxa o próximo elegvel. termo_link opcional."""
    try:
        return motor.desistir_na_montagem(convocacao_id, termo_link)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/consulta/{convocacao_id}/termo")
def consulta_termo(convocacao_id: int, link: str = Form(None)):
    """Grava/atualiza o link do termo de desistência (pode vir depois)."""
    try:
        return motor.salvar_termo_link(convocacao_id, link)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/convocacao/{convocacao_id}/termo")
def convocacao_termo(convocacao_id: int, link: str = Form(None)):
    """Alias: grava/atualiza o link do termo de desistência de uma convocação."""
    try:
        return motor.salvar_termo_link(convocacao_id, link)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/consulta/{convocacao_id}/desfazer")
def consulta_desfazer(convocacao_id: int):
    try:
        return motor.consulta_desfazer(convocacao_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/chamada/{chamada_id}/publicar")
def chamada_publicar(chamada_id: int):
    try:
        return motor.publicar_chamada(chamada_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/processos/{pid}/chamada-todos")
def chamada_todos(pid: int):
    """Conveniência: gera a próxima chamada de matrícula de CADA curso do processo.
    Para cursos sem 1ª chamada ainda, gera a 1ª (se a verificação do curso estiver
    completa); para os demais, gera a próxima. Cursos com verificação pendente são
    pulados e reportados."""
    conn = db.get_conn()
    curso_ids = [r["id"] for r in conn.execute(
        "SELECT id FROM curso WHERE processo_id=? ORDER BY nome", (pid,)).fetchall()]
    conn.close()
    feitos, pulados = [], []
    for cid in curso_ids:
        conn = db.get_conn()
        crow = conn.execute("SELECT nome FROM curso WHERE id=?", (cid,)).fetchone()
        tem_1a = conn.execute("""SELECT COUNT(*) n FROM chamada
            WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?""",
            (pid, cid)).fetchone()["n"] > 0
        conn.close()
        try:
            if tem_1a:
                r = motor.gerar_chamada_matricula(pid, cid)
            else:
                r = motor.gerar_primeira_chamada(pid, cid)
            feitos.append({"curso": crow["nome"], "numero": r["numero"]})
        except ValueError as e:
            pulados.append({"curso": crow["nome"], "motivo": str(e)})
    return {"feitos": feitos, "pulados": pulados}


@app.get("/api/processos/{pid}/hetero-pendente")
def hetero_pendente(pid: int):
    return {"pendentes": motor.hetero_pendente(pid)}


@app.get("/api/processos/{pid}/chamadas")
def listar_chamadas(pid: int):
    conn = db.get_conn()
    chs = conn.execute("""SELECT ch.*, cu.nome curso_nome FROM chamada ch
                          LEFT JOIN curso cu ON cu.id=ch.curso_id
                          WHERE ch.processo_id=?
                          ORDER BY cu.nome, ch.tipo, ch.numero""", (pid,)).fetchall()
    # última chamada de matrícula POR CURSO (para saber o que é corrigível/excluível)
    ultimas = {}
    for r in conn.execute("""SELECT curso_id, MAX(numero) n FROM chamada
                             WHERE processo_id=? AND tipo='MATRICULA'
                             GROUP BY curso_id""", (pid,)).fetchall():
        ultimas[r["curso_id"]] = r["n"]
    out = []
    for ch in chs:
        convs = conn.execute("""
            SELECT cv.id, cv.candidato_id, cv.vaga_id, cv.modalidade_convocacao,
                   cv.resultado, cv.termo_link, c.nome, c.inscricao, c.cpf,
                   c.email, c.telefone, c.modalidade_inscricao,
                   v.modalidade_original, cu.nome curso_nome, cu.tipo curso_tipo,
                   (SELECT l.motivo FROM log_decisao l
                      WHERE l.candidato_id=cv.candidato_id AND l.chamada_id=cv.chamada_id
                        AND l.acao='CONVOCADO'
                      ORDER BY l.id DESC LIMIT 1) motivo_convocacao
            FROM convocacao cv
            JOIN candidato c ON c.id=cv.candidato_id
            JOIN curso cu ON cu.id=c.curso_id
            LEFT JOIN vaga v ON v.id=cv.vaga_id
            WHERE cv.chamada_id=? ORDER BY cu.nome, cv.id""", (ch["id"],)).fetchall()
        ult = ultimas.get(ch["curso_id"])
        corrigivel = (ch["tipo"] == "MATRICULA" and ch["numero"] == ult and not ch["em_montagem"])
        # excluível: é a última chamada de matrícula do curso, publicada, e não é a 1ª
        excluivel = (ch["tipo"] == "MATRICULA" and ch["numero"] == ult
                     and ch["numero"] > 1 and not ch["em_montagem"])
        out.append({**dict(ch), "corrigivel": corrigivel, "excluivel": excluivel,
                    "convocacoes": [dict(x) for x in convs]})
    conn.close()
    return out


@app.get("/api/chamada/{chamada_id}/edital-notas")
def edital_notas(chamada_id: int):
    """Devolve as notas de legenda (origem da vaga) para a tabela do edital.
    Mapa {convocacao_id: nota}. A numeração (1),(2)... é feita no front, na ordem
    em que ele renderiza as linhas, para a marca bater com o número da nota."""
    conn = db.get_conn()
    try:
        return edital.notas_por_chamada(conn, chamada_id)
    finally:
        conn.close()


@app.post("/api/convocacao/{cid}/resultado")
def convocacao_resultado(cid: int, resultado: str = Form(...)):
    motor.registrar_matricula(cid, resultado)
    return {"ok": True}


@app.post("/api/convocacao/{cid}/corrigir")
def convocacao_corrigir(cid: int):
    try:
        return motor.corrigir_convocacao(cid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/chamada/{chamada_id}/excluir")
def chamada_excluir(chamada_id: int, request: Request):
    exigir_admin(request)
    try:
        return motor.excluir_chamada(chamada_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# --------- Vagas --------------------------------------------------------------
@app.get("/api/processos/{pid}/vagas")
def listar_vagas(pid: int):
    conn = db.get_conn()
    rows = conn.execute("""
        SELECT v.*, c.nome cand_nome, cu.nome curso_nome
        FROM vaga v JOIN curso cu ON cu.id=v.curso_id
        LEFT JOIN candidato c ON c.id=v.candidato_atual_id
        WHERE cu.processo_id=? ORDER BY v.curso_id, v.modalidade_original, v.id""",
        (pid,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        # Para vagas livres (sem ocupante e ainda abertas/liberadas), verifica na
        # hora se ainda há alguém elegível. Se não houver, a lista esgotou.
        d["sem_elegivel"] = False
        if not r["candidato_atual_id"] and r["status"] in ("ABERTA", "LIBERADA"):
            d["sem_elegivel"] = not motor.vaga_tem_elegivel(conn, r)
        out.append(d)
    conn.close()
    return out


@app.post("/api/vaga/{vid}/liberar")
def liberar_vaga(vid: int):
    motor.liberar_vaga_pos_aulas(vid)
    return {"ok": True}


# --------- Rastreabilidade ----------------------------------------------------
@app.get("/api/processos/{pid}/log")
def log(pid: int, acao: str = None, chamada: int = None):
    conn = db.get_conn()
    # traz também o tipo e o número da chamada a que a linha pertence (quando houver)
    q = """SELECT l.*, c.nome cand_nome, cu.nome curso_nome,
                  ch.tipo chamada_tipo, ch.numero chamada_numero,
                  (SELECT cv.termo_link FROM convocacao cv
                     WHERE cv.candidato_id=l.candidato_id AND cv.resultado='DESISTENTE'
                     ORDER BY cv.id DESC LIMIT 1) termo_link
           FROM log_decisao l
           LEFT JOIN candidato c ON c.id=l.candidato_id
           LEFT JOIN curso cu ON cu.id=c.curso_id
           LEFT JOIN chamada ch ON ch.id=l.chamada_id
           WHERE l.processo_id=?"""
    params = [pid]
    if acao:
        q += " AND l.acao=?"; params.append(acao)
    if chamada is not None:
        # só linhas de chamada de MATRÍCULA com aquele número
        q += " AND ch.tipo='MATRICULA' AND ch.numero=?"; params.append(chamada)
    q += " ORDER BY l.id DESC LIMIT 500"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/processos/{pid}/chamadas-numeros")
def chamadas_numeros(pid: int):
    """Números DISTINTOS das chamadas de matrícula, para popular o filtro do log.
    Como as chamadas agora são por curso, vários cursos podem ter a mesma "1ª
    chamada"; o filtro do log é por número, então listamos cada número uma vez."""
    conn = db.get_conn()
    rows = conn.execute("""SELECT DISTINCT numero FROM chamada
                          WHERE processo_id=? AND tipo='MATRICULA'
                          ORDER BY numero""", (pid,)).fetchall()
    conn.close()
    return [r["numero"] for r in rows]


# --------- Regras de remanejamento (tabela única, editável) ------------------
@app.get("/api/remanejamento")
def remanejamento():
    return {"ordem": get_ordem_completa(),
            "modalidades": modalidades_disponiveis()}


@app.post("/api/remanejamento")
def salvar_remanejamento(request: Request, ordem: str = Form(...)):
    """Recebe a ordem editada como JSON {origem: [destinos]} e regrava."""
    exigir_admin(request)
    try:
        nova = json.loads(ordem)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Ordem inválida (JSON malformado).")
    salvar_ordem(nova)
    return {"ok": True}


# --------- Consulta global de candidatos -------------------------------------
@app.get("/api/busca-candidatos")
def busca_candidatos(q: str = ""):
    """Busca candidatos em TODOS os processos por nome (parcial), inscrição ou CPF.

    Somente leitura: não altera nada. Retorna uma linha por ocorrência do candidato
    (a mesma pessoa pode aparecer em vários processos/cursos). O front usa o id para
    abrir a ficha completa (que já existe em /api/candidato/{id}).
    """
    termo = (q or "").strip()
    if len(termo) < 2:
        return []
    like = f"%{termo}%"
    # para o CPF, compara só dígitos dos dois lados (o termo digitado e o CPF
    # gravado), para casar com ou sem pontuação.
    so_digitos = "".join(ch for ch in termo if ch.isdigit())
    like_cpf = f"%{so_digitos}%" if so_digitos else "\x00sem-cpf\x00"
    conn = db.get_conn()
    rows = conn.execute("""
        SELECT c.id, c.nome, c.inscricao, c.cpf, c.email, c.telefone,
               c.situacao_banca, c.modalidade_inscricao, c.modalidade_classificacao,
               cu.nome curso_nome, p.id processo_id, p.nome processo_nome
        FROM candidato c
        JOIN curso cu ON cu.id = c.curso_id
        JOIN processo p ON p.id = cu.processo_id
        WHERE c.nome LIKE ? COLLATE NOCASE
           OR c.inscricao LIKE ?
           OR REPLACE(REPLACE(REPLACE(COALESCE(c.cpf,''),'.',''),'-',''),' ','') LIKE ?
        ORDER BY c.nome, p.id DESC
        LIMIT 200
    """, (like, like, like_cpf)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# --------- Lista geral de candidatos de um curso (retrato atual) -------------
@app.get("/api/curso/{curso_id}/candidatos")
def curso_candidatos(curso_id: int):
    """Retrato de TODOS os candidatos do curso, com a situação atual e, para quem
    ainda aguarda, a estimativa de chance. Reflete o estado após a última chamada."""
    conn = db.get_conn()
    curso = conn.execute("SELECT nome FROM curso WHERE id=?", (curso_id,)).fetchone()
    if not curso:
        conn.close(); raise HTTPException(404, detail="Curso não encontrado.")
    rows = conn.execute("""SELECT c.id, c.posicao_geral, c.inscricao, c.nome,
               c.modalidade_inscricao, c.modalidade_classificacao, c.nota,
               c.situacao_banca, e.situacao_atual, e.matriculado, e.modalidade_matricula
            FROM candidato c JOIN elegibilidade e ON e.candidato_id=c.id
            WHERE c.curso_id=?
            ORDER BY (c.posicao_geral IS NULL), c.posicao_geral, c.nome""",
        (curso_id,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        ch = motor.estimar_chance(r["id"])
        d["chance_faixa"] = ch["faixa"] if ch else None
        d["chance_detalhe"] = ch.get("detalhe") if ch else None
        out.append(d)
    return {"curso": curso["nome"], "total": len(out), "candidatos": out}


# --------- Candidato (ficha completa) ----------------------------------------
@app.post("/api/candidato/{cid}/contato")
def candidato_contato(cid: int, email: str = Form(""), telefone: str = Form("")):
    """Atualiza apenas os dados de contato (email/telefone) do candidato. Não toca
    em classificação. Disponível para admin e operador (não é ação destrutiva)."""
    conn = db.get_conn()
    existe = conn.execute("SELECT id FROM candidato WHERE id=?", (cid,)).fetchone()
    if not existe:
        conn.close()
        raise HTTPException(404, detail="Candidato não encontrado.")
    conn.execute("UPDATE candidato SET email=?, telefone=? WHERE id=?",
                 ((email or "").strip() or None, (telefone or "").strip() or None, cid))
    conn.commit(); conn.close()
    return {"ok": True}


@app.get("/api/candidato/{cid}")
def candidato(cid: int):
    conn = db.get_conn()
    c = conn.execute("""SELECT c.*, e.*, cu.nome curso_nome FROM candidato c
                        JOIN elegibilidade e ON e.candidato_id=c.id
                        JOIN curso cu ON cu.id=c.curso_id
                        WHERE c.id=?""", (cid,)).fetchone()
    # histórico com o tipo e número da chamada a que cada linha pertence
    logs = conn.execute("""SELECT l.*, ch.tipo chamada_tipo, ch.numero chamada_numero
                           FROM log_decisao l
                           LEFT JOIN chamada ch ON ch.id=l.chamada_id
                           WHERE l.candidato_id=?
                           ORDER BY l.id""", (cid,)).fetchall()
    # link do termo de desistência, se o candidato desistiu (na convocação DESISTENTE).
    # Traz também o id da convocação, para permitir anexar/editar o termo pela ficha.
    termo = conn.execute("""SELECT id, termo_link FROM convocacao
                           WHERE candidato_id=? AND resultado='DESISTENTE'
                           ORDER BY id DESC LIMIT 1""", (cid,)).fetchone()
    conn.close()
    if not c:
        raise HTTPException(404)
    d = dict(c)
    d["termo_link"] = termo["termo_link"] if termo else None
    d["desistencia_conv_id"] = termo["id"] if termo else None
    chance = motor.estimar_chance(cid)
    return {"candidato": d, "historico": [dict(l) for l in logs], "chance": chance}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
