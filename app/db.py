"""
Camada de banco de dados (SQLite).

Princípios de modelagem (derivados da Especificação Funcional):
  - A CLASSIFICAÇÃO ORIGINAL é imutável: guardamos as posições exatamente
    como vieram da banca, e nunca as reescrevemos (§4, §45).
  - A ELEGIBILIDADE ATUAL é uma camada separada e mutável (flags por
    candidato/modalidade) — é isso que o motor lê e atualiza (§4).
  - Cada VAGA tem vida própria: modalidade_original / modalidade_atual /
    modalidade_ultima_matricula (§33, §34, §38).
  - Tudo gera rastreabilidade: cada decisão registra o porquê (§41).
"""

import sqlite3
import os
import hashlib
import hmac
import secrets
from pathlib import Path

# Fuso horário dos registros (criado_em). As datas são gravadas com
# datetime('now','-3 hours'): partimos de 'now' (que o SQLite dá SEMPRE em UTC,
# em qualquer sistema) e subtraímos 3 horas para o horário de Brasília (UTC-3).
# É portável — funciona igual no Windows local e no Render — e não depende do
# fuso do sistema operacional nem da variável TZ (que no Windows não é confiável).
# O Brasil não tem mais horário de verão desde 2019, então o offset é fixo.
_OFFSET_BRASILIA = "-3 hours"


def agora():
    """Data/hora atual no horário de Brasília (UTC-3), como 'AAAA-MM-DD HH:MM:SS'.
    Portável: calcula a partir do UTC, sem depender do fuso do sistema operacional
    nem da variável TZ. Usado para gravar criado_em de forma consistente no
    Windows (local) e no Render (UTC). O Brasil não tem horário de verão desde 2019."""
    from datetime import datetime, timezone, timedelta
    return (datetime.now(timezone.utc) + timedelta(hours=-3)).strftime("%Y-%m-%d %H:%M:%S")

# Caminho do banco. Localmente cai em convoca_v2.db na pasta do projeto.
# No Render, a variável de ambiente CONVOCA_DB_PATH aponta para o disco
# persistente (ex.: /var/data/convoca_v2.db), onde os dados sobrevivem a
# reinicios e novos deploys.
_env_path = os.environ.get("CONVOCA_DB_PATH")
if _env_path:
    DB_PATH = Path(_env_path)
else:
    DB_PATH = Path(__file__).resolve().parent.parent / "convoca_v2.db"

# Modalidades reconhecidas pelo sistema (siglas da planilha da banca).
MODALIDADES = [
    "AC",
    "LI_EP", "LI_PPI", "LI_Q", "LI_PcD",
    "LB_EP", "LB_PPI", "LB_Q", "LB_PcD",
    "V_EFA", "V_PcD",
]

# Modalidades consideradas PPI (sujeitas à heteroidentificação) — §8.
MODALIDADES_PPI = ["LB_PPI", "LI_PPI"]

# Modalidades Quilombolas (sujeitas à análise documental de pertencimento).
MODALIDADES_Q = ["LB_Q", "LI_Q"]

# Modalidades que passam por alguma verificação de banca antes da matrícula
# (heteroidentificação para PPI, análise documental para Q).
MODALIDADES_VERIFICACAO = MODALIDADES_PPI + MODALIDADES_Q

# Modalidades de reserva de vaga (tudo que não é AC).
MODALIDADES_RESERVA = [m for m in MODALIDADES if m != "AC"]


def get_conn():
    # garante que a pasta do banco exista (importante no disco persistente do Render)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    # ---- Processo seletivo -------------------------------------------------
    c.execute("""
    CREATE TABLE IF NOT EXISTS processo (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        criado_em TEXT DEFAULT (datetime('now','-3 hours'))
    )""")

    # ---- Curso -------------------------------------------------------------
    c.execute("""
    CREATE TABLE IF NOT EXISTS curso (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        processo_id INTEGER NOT NULL REFERENCES processo(id),
        codigo TEXT,
        nome TEXT NOT NULL,
        tipo TEXT,                     -- Integrado | Subsequente | Superior (rotulo p/ exportacao; NAO afeta vagas nem o motor)
        UNIQUE(processo_id, nome)
    )""")

    # ---- Candidato: CLASSIFICAÇÃO ORIGINAL (imutável) ----------------------
    # As colunas pos_* guardam a posição do candidato em cada lista, tal como
    # a banca entregou. NULL = candidato não figura naquela lista.
    pos_cols = ",\n        ".join(f"pos_{m.lower()} INTEGER" for m in MODALIDADES)
    c.execute(f"""
    CREATE TABLE IF NOT EXISTS candidato (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        curso_id INTEGER NOT NULL REFERENCES curso(id),
        posicao_geral INTEGER,
        inscricao TEXT NOT NULL,
        cpf TEXT,
        nome TEXT NOT NULL,
        modalidade_inscricao TEXT,
        nota REAL,
        situacao_banca TEXT,              -- CLASSIFICADO | LISTA DE ESPERA
        modalidade_classificacao TEXT,    -- modalidade em que a banca o classificou
        email TEXT,                       -- contato (opcional) — não afeta classificação
        telefone TEXT,                    -- contato (opcional) — não afeta classificação
        {pos_cols},
        UNIQUE(curso_id, inscricao)
    )""")

    # ---- Elegibilidade atual (MUTÁVEL) -------------------------------------
    # Flags que o motor consulta e altera ao longo das chamadas.
    c.execute("""
    CREATE TABLE IF NOT EXISTS elegibilidade (
        candidato_id INTEGER PRIMARY KEY REFERENCES candidato(id),
        convocado_hetero INTEGER DEFAULT 0,      -- foi chamado p/ heteroidentificação?
        resultado_hetero TEXT,                   -- HOMOLOGADO | INDEFERIDO | AUSENTE | NULL
        cotas_bloqueadas INTEGER DEFAULT 0,      -- §13/§14/§19: só pode AC
        ja_chamado_reserva INTEGER DEFAULT 0,    -- §19: já foi convocado em cota
        situacao_atual TEXT DEFAULT 'AGUARDANDO',-- AGUARDANDO|CONVOCADO|MATRICULADO|
                                                 -- ELIMINADO|SO_AC|PERDEU_VAGA
        matriculado INTEGER DEFAULT 0,
        modalidade_matricula TEXT
    )""")

    # ---- Vaga --------------------------------------------------------------
    c.execute("""
    CREATE TABLE IF NOT EXISTS vaga (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        curso_id INTEGER NOT NULL REFERENCES curso(id),
        modalidade_original TEXT NOT NULL,
        modalidade_atual TEXT NOT NULL,
        modalidade_ultima_matricula TEXT,
        preenchida INTEGER DEFAULT 0,
        candidato_atual_id INTEGER REFERENCES candidato(id),
        status TEXT DEFAULT 'ABERTA'   -- ABERTA | PREENCHIDA | LIBERADA
    )""")

    # ---- Ordem de remanejamento (PARAMETRIZÁVEL e VERSIONADA) --------------
    # Cada linha: para uma modalidade de origem, o passo N aponta a modalidade
    # de destino. Versão + vigência tornam a legislação auditável no tempo.
    c.execute("""
    CREATE TABLE IF NOT EXISTS remanejamento_regra (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        versao TEXT NOT NULL,
        vigente INTEGER DEFAULT 0,
        origem TEXT NOT NULL,
        passo INTEGER NOT NULL,
        destino TEXT NOT NULL,
        UNIQUE(versao, origem, passo)
    )""")

    # ---- Chamadas ----------------------------------------------------------
    # curso_id: a partir da Etapa "chamadas por curso", cada chamada de matrícula
    # pertence a um curso e sua numeração é por curso. Pode ser NULL em chamadas
    # antigas (geradas antes dessa mudança) e nas de HETERO (que são do processo).
    # em_montagem: 1 = chamada de consulta ainda sendo montada (2ª em diante,
    # fluxo interativo); 0 = chamada publicada/oficial. Chamadas geradas "de uma
    # vez" nascem já com em_montagem=0.
    c.execute("""
    CREATE TABLE IF NOT EXISTS chamada (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        processo_id INTEGER NOT NULL REFERENCES processo(id),
        curso_id INTEGER REFERENCES curso(id),
        numero INTEGER NOT NULL,
        tipo TEXT NOT NULL,            -- HETERO | MATRICULA
        em_montagem INTEGER DEFAULT 0,
        criado_em TEXT DEFAULT (datetime('now','-3 hours'))
    )""")

    # ---- Convocações (itens de uma chamada) --------------------------------
    # Os campos snap_* guardam o estado ANTES de registrar o resultado, para
    # permitir reverter uma correção com precisão.
    c.execute("""
    CREATE TABLE IF NOT EXISTS convocacao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chamada_id INTEGER NOT NULL REFERENCES chamada(id),
        candidato_id INTEGER NOT NULL REFERENCES candidato(id),
        vaga_id INTEGER REFERENCES vaga(id),
        modalidade_convocacao TEXT,
        resultado TEXT,                -- p/ matrícula: HOMOLOGADO|INDEFERIDO|
                                       -- NAO_COMPARECEU|NAO_REALIZOU|DESISTENTE
        bloqueou_cotas INTEGER DEFAULT 0,  -- este resultado foi o que bloqueou as cotas?
        snap_situacao TEXT,                -- situacao_atual do candidato antes
        snap_vaga_status TEXT,             -- status da vaga antes
        snap_vaga_mod_atual TEXT,          -- modalidade_atual da vaga antes
        snap_vaga_mod_ultima TEXT,         -- modalidade_ultima_matricula antes
        termo_link TEXT                    -- link do termo de desistência (Drive etc.)
    )""")

    # ---- Log de rastreabilidade (§41) --------------------------------------
    c.execute("""
    CREATE TABLE IF NOT EXISTS log_decisao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        processo_id INTEGER REFERENCES processo(id),
        chamada_id INTEGER REFERENCES chamada(id),
        candidato_id INTEGER REFERENCES candidato(id),
        vaga_id INTEGER REFERENCES vaga(id),
        modalidade TEXT,
        acao TEXT,          -- CONVOCADO | PULADO | REMANEJADA | VAGA_NAO_PREENCHIDA ...
        motivo TEXT,
        autor TEXT,         -- username de quem executou a ação (NULL = legado/sistema)
        criado_em TEXT DEFAULT (datetime('now','-3 hours'))
    )""")

    # ---- Usuários do sistema (acesso e perfis) -----------------------------
    # Admin: gerencia usuários e executa ações destrutivas (excluir processo/curso/
    # chamada/hetero, editar regras). Operador: opera o sistema (importar, convocar,
    # matricular) sem as ações acima. A senha é guardada apenas como hash PBKDF2.
    c.execute("""
    CREATE TABLE IF NOT EXISTS usuario (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        nome TEXT,
        senha_hash TEXT NOT NULL,
        perfil TEXT NOT NULL DEFAULT 'operador',   -- 'admin' | 'operador'
        ativo INTEGER NOT NULL DEFAULT 1,
        criado_em TEXT DEFAULT (datetime('now','-3 hours'))
    )""")

    # ---- Registro de acesso (auditoria de login) ---------------------------
    # Guarda cada entrada/saída do sistema. Visível apenas para admin.
    c.execute("""
    CREATE TABLE IF NOT EXISTS log_acesso (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT,
        evento TEXT,        -- LOGIN_OK | LOGIN_FALHA | LOGOUT
        ip TEXT,
        criado_em TEXT DEFAULT (datetime('now','-3 hours'))
    )""")

    conn.commit()

    # ---- Migrações para bancos já existentes (idempotentes) ----------------
    # adiciona curso_id em chamada se um banco antigo não tiver a coluna.
    cols = [r["name"] for r in c.execute("PRAGMA table_info(chamada)").fetchall()]
    if "curso_id" not in cols:
        c.execute("ALTER TABLE chamada ADD COLUMN curso_id INTEGER REFERENCES curso(id)")
        conn.commit()
    if "em_montagem" not in cols:
        c.execute("ALTER TABLE chamada ADD COLUMN em_montagem INTEGER DEFAULT 0")
        conn.commit()

    # adiciona termo_link em convocacao se um banco antigo não tiver a coluna.
    cols_cv = [r["name"] for r in c.execute("PRAGMA table_info(convocacao)").fetchall()]
    if "termo_link" not in cols_cv:
        c.execute("ALTER TABLE convocacao ADD COLUMN termo_link TEXT")
        conn.commit()

    # adiciona email/telefone em candidato (dados de contato, opcionais) se um
    # banco antigo não tiver as colunas. Não afetam classificação nem convocação:
    # servem só para facilitar o contato com o candidato na hora da chamada.
    cols_cand = [r["name"] for r in c.execute("PRAGMA table_info(candidato)").fetchall()]
    if "email" not in cols_cand:
        c.execute("ALTER TABLE candidato ADD COLUMN email TEXT")
        conn.commit()
    if "telefone" not in cols_cand:
        c.execute("ALTER TABLE candidato ADD COLUMN telefone TEXT")
        conn.commit()

    # adiciona autor em log_decisao se um banco antigo não tiver a coluna. Registros
    # antigos (da época da senha única) ficam com autor NULL = 'não informado'.
    cols_log = [r["name"] for r in c.execute("PRAGMA table_info(log_decisao)").fetchall()]
    if "autor" not in cols_log:
        c.execute("ALTER TABLE log_decisao ADD COLUMN autor TEXT")
        conn.commit()

    # adiciona tipo em curso (rotulo Integrado/Subsequente/Superior) se um banco
    # antigo não tiver a coluna. É apenas um rótulo para exibição e exportação ao
    # sistema de formulários: NÃO cria vagas nem altera a geração de chamadas.
    cols_curso = [r["name"] for r in c.execute("PRAGMA table_info(curso)").fetchall()]
    if "tipo" not in cols_curso:
        c.execute("ALTER TABLE curso ADD COLUMN tipo TEXT")
        conn.commit()

    conn.close()


# ============================================================================
# Usuários: hash de senha (PBKDF2, biblioteca padrão) e CRUD
# ============================================================================
# O hash fica no formato "pbkdf2_sha256$<iter>$<salt_hex>$<hash_hex>". Nunca
# guardamos a senha em texto. Comparamos sempre com hmac.compare_digest.
_PBKDF2_ITER = 240000


def hash_senha(senha: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, _PBKDF2_ITER)
    return f"pbkdf2_sha256${_PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def verificar_senha(senha: str, armazenado: str) -> bool:
    try:
        algo, iter_s, salt_hex, hash_hex = armazenado.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"),
                                 bytes.fromhex(salt_hex), int(iter_s))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


def listar_usuarios():
    conn = get_conn()
    rows = conn.execute("""SELECT id, username, nome, perfil, ativo, criado_em
                          FROM usuario ORDER BY ativo DESC, username""").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def buscar_usuario(username):
    conn = get_conn()
    row = conn.execute("SELECT * FROM usuario WHERE username=? COLLATE NOCASE",
                       (username,)).fetchone()
    conn.close()
    return dict(row) if row else None


def criar_usuario(username, nome, senha, perfil="operador"):
    """Cria um usuário. Lança ValueError se o username já existir ou for inválido."""
    username = (username or "").strip()
    if not username:
        raise ValueError("Informe um nome de usuário.")
    if not senha or len(senha) < 6:
        raise ValueError("A senha deve ter ao menos 6 caracteres.")
    if perfil not in ("admin", "operador"):
        raise ValueError("Perfil inválido.")
    conn = get_conn()
    try:
        conn.execute("""INSERT INTO usuario (username, nome, senha_hash, perfil)
                        VALUES (?,?,?,?)""",
                     (username, (nome or "").strip() or None, hash_senha(senha), perfil))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise ValueError("Já existe um usuário com esse nome.")
    conn.close()


def atualizar_usuario(user_id, nome=None, perfil=None, ativo=None, senha=None):
    """Atualiza campos de um usuário. Só mexe no que for passado (não-None)."""
    sets, vals = [], []
    if nome is not None:
        sets.append("nome=?"); vals.append(nome.strip() or None)
    if perfil is not None:
        if perfil not in ("admin", "operador"):
            raise ValueError("Perfil inválido.")
        sets.append("perfil=?"); vals.append(perfil)
    if ativo is not None:
        sets.append("ativo=?"); vals.append(1 if ativo else 0)
    if senha is not None:
        if len(senha) < 6:
            raise ValueError("A senha deve ter ao menos 6 caracteres.")
        sets.append("senha_hash=?"); vals.append(hash_senha(senha))
    if not sets:
        return
    vals.append(user_id)
    conn = get_conn()
    conn.execute(f"UPDATE usuario SET {', '.join(sets)} WHERE id=?", vals)
    conn.commit()
    conn.close()


def registrar_acesso(username, evento, ip=None):
    """Grava um evento de acesso (LOGIN_OK | LOGIN_FALHA | LOGOUT)."""
    conn = get_conn()
    conn.execute("INSERT INTO log_acesso (username, evento, ip, criado_em) VALUES (?,?,?,?)",
                 (username, evento, ip, agora()))
    conn.commit()
    conn.close()


def listar_acessos(limite=300):
    conn = get_conn()
    rows = conn.execute("""SELECT username, evento, ip, criado_em
                          FROM log_acesso ORDER BY id DESC LIMIT ?""", (limite,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    init_db()
    print(f"Banco inicializado em {DB_PATH}")
