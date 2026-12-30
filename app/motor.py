"""
Motor de decisão — o coração do sistema.

Implementa as regras da Especificação Funcional:
  §8-§16  heteroidentificação antecipada dos PPI (classificados + lista de espera)
  §13/§14 indeferido/ausente -> bloqueia TODAS as cotas, mantém só AC
  §19     uma única oportunidade em reserva: chamado em cota depois não vai p/ outra
  §24/§43 procurar o próximo ELEGÍVEL (10 verificações) antes de convocar
  §26-§29 remanejamento quando não há elegível (ordem parametrizável; V_EFA especial)
  §38     vaga reaberta volta pela modalidade da ÚLTIMA matrícula, não a original
  §41     toda decisão registra o porquê (log de rastreabilidade)

O motor NUNCA reclassifica: só lê a classificação original e decide elegibilidade.
"""

import contextvars
from .db import (get_conn, agora, MODALIDADES, MODALIDADES_PPI, MODALIDADES_Q,
                 MODALIDADES_VERIFICACAO)
from .remanejamento import get_ordem_vigente

# Autor da ação em curso (username do usuário logado). A rota define isso antes
# de chamar o motor, e o _log grava junto de cada registro. Usamos contextvars
# para não precisar passar o autor por todas as assinaturas do motor. Em ações
# automticas/sem usuário (ex.: scripts), fica None = 'não informado'.
_autor_atual = contextvars.ContextVar("autor_atual", default=None)


def definir_autor(username):
    """Define o autor da ação em curso (chamado pelas rotas). Devolve o token
    para reset, embora na prática cada requisição tenha seu próprio contexto."""
    return _autor_atual.set(username)


def _cadeia_remanejamento(ordem, modalidade):
    """Devolve a lista de destinos de remanejamento para 'modalidade', tolerante
    à grafia (LB_PCD vs LB_PcD). Procura a chave exata; se não achar, procura
    ignorando maiúsculas/minúsculas. Retorna [] se não houver regra."""
    if modalidade in ordem:
        return ordem[modalidade]
    up = str(modalidade).upper()
    for k, v in ordem.items():
        if k.upper() == up:
            return v
    return []


# ----------------------------------------------------------------------------- 
# ETAPA 0a — Derivar as vagas a partir da classificação da banca (na importação)
# ----------------------------------------------------------------------------- 
def derivar_vagas(processo_id, curso_id):
    """Cria as vagas ofertadas a partir da classificação da banca: uma vaga por
    candidato CLASSIFICADO, na modalidade em que a banca o classificou. Guarda o
    candidato como 'titular' da vaga (candidato_atual_id), mas NÃO gera chamada
    nem convoca ninguém. A convocação (1ª chamada) só acontece depois da hetero.
    A estrutura de vagas reflete a oferta da banca e não muda com a hetero."""
    conn = get_conn()
    cur = conn.cursor()
    ja = cur.execute("SELECT COUNT(*) n FROM vaga WHERE curso_id=?", (curso_id,)).fetchone()["n"]
    if ja:
        conn.close()
        return {"erro": "Vagas já foram derivadas para este curso."}

    classificados = cur.execute("""
        SELECT * FROM candidato
        WHERE curso_id=? AND UPPER(situacao_banca)='CLASSIFICADO'
        ORDER BY posicao_geral""", (curso_id,)).fetchall()

    n = 0
    for c in classificados:
        mod = c["modalidade_classificacao"]
        # titular da vaga = o classificado pela banca; status ABERTA (ainda não convocado)
        cur.execute("""INSERT INTO vaga (curso_id, modalidade_original, modalidade_atual,
                       candidato_atual_id, status) VALUES (?,?,?,?, 'ABERTA')""",
                    (curso_id, mod, mod, c["id"]))
        n += 1

    conn.commit()
    conn.close()
    return {"vagas_criadas": n}


# ----------------------------------------------------------------------------- 
# ETAPA 0b — Gerar a 1ª chamada (botão, DEPOIS da heteroidentificação)
# ----------------------------------------------------------------------------- 
def hetero_pendente(processo_id):
    """Retorna a lista de nomes de PPI convocados que ainda não têm resultado de
    hetero. Se a lista estiver vazia, a hetero está completa (ou não houve PPI)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT c.nome FROM convocacao cv
        JOIN chamada ch ON ch.id=cv.chamada_id AND ch.tipo='HETERO'
        JOIN candidato c ON c.id=cv.candidato_id
        JOIN elegibilidade e ON e.candidato_id=c.id
        WHERE ch.processo_id=? AND e.resultado_hetero IS NULL
        ORDER BY c.nome""", (processo_id,)).fetchall()
    conn.close()
    return [r["nome"] for r in rows]


def gerar_primeira_chamada(processo_id, curso_id):
    """Gera a 1ª chamada de um CURSO, DEPOIS da verificação (hetero/documental).

    Para cada vaga do curso (na ordem da banca), o titular classificado pela banca
    é convocado SE for elegível na modalidade da vaga. Como a verificação já foi
    lançada:
      - PPI homologado (ou vaga não-PPI): convoca o titular, como a banca definiu;
      - PPI indeferido/ausente: a vaga é REMANEJADA para o próximo elegível da
        cadeia; o titular indeferido, com cotas já bloqueadas, segue só em AC.

    Bloqueia se houver, NESTE curso, alguém sem resultado de verificação, ou se a
    1ª chamada do curso já foi gerada."""
    conn = get_conn()
    cur = conn.cursor()

    # trava: verificação completa PARA ESTE CURSO (PPI/Q daquele curso com resultado)
    pend = cur.execute("""
        SELECT COUNT(*) n FROM convocacao cv
        JOIN chamada ch ON ch.id=cv.chamada_id AND ch.tipo='HETERO'
        JOIN candidato c ON c.id=cv.candidato_id
        JOIN elegibilidade e ON e.candidato_id=c.id
        WHERE ch.processo_id=? AND c.curso_id=? AND e.resultado_hetero IS NULL""",
        (processo_id, curso_id)).fetchone()["n"]
    if pend:
        conn.close()
        raise ValueError(f"Verificação incompleta neste curso: {pend} candidato(s) sem "
                         f"resultado. Lance todos antes de gerar a 1ª chamada do curso.")

    ja = cur.execute("""SELECT COUNT(*) n FROM chamada
                        WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?""",
                     (processo_id, curso_id)).fetchone()["n"]
    if ja:
        conn.close()
        raise ValueError("A 1ª chamada deste curso já foi gerada.")

    ordem = get_ordem_vigente(conn)
    n_ch = _proximo_numero(conn, processo_id, "MATRICULA", curso_id)
    # A 1ª chamada nasce EM MONTAGEM: os convocados são gerados normalmente (mesma
    # regra PPI/hetero de sempre), mas a chamada não é publicada de imediato. Isso
    # permite marcar, antes de publicar, quem já formalizou desistência e puxar o
    # próximo elegvel. Ao publicar, vira oficial como qualquer chamada.
    cur.execute("INSERT INTO chamada (processo_id, curso_id, numero, tipo, em_montagem, criado_em) "
                "VALUES (?,?,?,'MATRICULA',1,?)",
                (processo_id, curso_id, n_ch, agora()))
    chamada_id = cur.lastrowid

    # vagas do curso, na ordem da banca (id crescente = ordem de classificação)
    vagas = cur.execute("""
        SELECT v.* FROM vaga v
        WHERE v.curso_id=? ORDER BY v.id""", (curso_id,)).fetchall()

    ja_convocados = set()
    resultado = []

    for v in vagas:
        curso_id = v["curso_id"]
        titular_id = v["candidato_atual_id"]
        mod_vaga = v["modalidade_original"]
        eh_ppi = mod_vaga in MODALIDADES_PPI

        escolhido = None
        mod_convocacao = None

        if not eh_ppi:
            # Vaga NÃO-PPI: a classificação da banca é soberana. A hetero não afeta.
            # Convoca o titular exatamente como a banca definiu, sem remanejar.
            if titular_id is not None and titular_id not in ja_convocados:
                tit = cur.execute("SELECT * FROM candidato WHERE id=?", (titular_id,)).fetchone()
                escolhido = tit
                mod_convocacao = mod_vaga
        else:
            # Vaga PPI: aqui, e só aqui, a heteroidentificação pesa.
            titular_ok = False
            if titular_id is not None and titular_id not in ja_convocados:
                tit = cur.execute("""SELECT c.*, e.* FROM candidato c
                                     JOIN elegibilidade e ON e.candidato_id=c.id
                                     WHERE c.id=?""", (titular_id,)).fetchone()
                ok, motivo = elegivel_para(tit, tit, mod_vaga)
                titular_ok = ok
                if not ok:
                    _log(conn, processo_id, chamada_id, titular_id, v["id"], mod_vaga,
                         "PULADO",
                         f"Titular PPI classificado em {mod_vaga} não homologado na "
                         f"heteroidentificação: {motivo}")
            if titular_ok:
                escolhido = tit
                mod_convocacao = mod_vaga
            else:
                # remaneja a vaga PPI pela cadeia (inclui a própria modalidade p/ o próximo da fila)
                cadeia = [mod_vaga] + _cadeia_remanejamento(ordem, mod_vaga)
                for i, mod in enumerate(cadeia):
                    cand = _proximo_elegivel(conn, curso_id, mod, processo_id, chamada_id,
                                             v["id"], ja_convocados,
                                             ignorar_classificados=True)
                    if cand:
                        escolhido = cand; mod_convocacao = mod
                        if mod != mod_vaga:
                            _log(conn, processo_id, chamada_id, None, v["id"], mod_vaga,
                                 "REMANEJADA",
                                 f"Titular PPI não homologado; vaga remanejada de {mod_vaga} para {mod}.")
                        break

        if escolhido:
            ja_convocados.add(escolhido["id"])
            reserva = (mod_convocacao != "AC")
            cur.execute("""INSERT INTO convocacao
                (chamada_id, candidato_id, vaga_id, modalidade_convocacao)
                VALUES (?,?,?,?)""", (chamada_id, escolhido["id"], v["id"], mod_convocacao))
            cur.execute("""UPDATE elegibilidade SET situacao_atual='CONVOCADO',
                           ja_chamado_reserva = CASE WHEN ? THEN 1 ELSE ja_chamado_reserva END
                           WHERE candidato_id=?""", (reserva, escolhido["id"]))
            cur.execute("UPDATE vaga SET modalidade_atual=?, candidato_atual_id=? WHERE id=?",
                        (mod_convocacao, escolhido["id"], v["id"]))
            origem_txt = ("classificado pela banca" if escolhido["id"] == titular_id
                          else "convocado por remanejamento")
            _log(conn, processo_id, chamada_id, escolhido["id"], v["id"], mod_convocacao,
                 "CONVOCADO",
                 f"1ª chamada: {origem_txt} em {mod_convocacao} "
                 f"({_pos_fmt(escolhido, mod_convocacao)}).")
            resultado.append({"vaga_id": v["id"], "candidato": escolhido["nome"],
                              "inscricao": escolhido["inscricao"],
                              "modalidade_original": mod_vaga,
                              "modalidade_convocacao": mod_convocacao})
        else:
            cur.execute("UPDATE vaga SET candidato_atual_id=NULL WHERE id=?", (v["id"],))
            _log(conn, processo_id, chamada_id, None, v["id"], mod_vaga,
                 "VAGA_NAO_PREENCHIDA",
                 f"Sem elegível a partir de {mod_vaga} após a heteroidentificação.")
            resultado.append({"vaga_id": v["id"], "candidato": None,
                              "modalidade_original": mod_vaga, "modalidade_convocacao": None})

    # -------------------------------------------------------------------------
    # SEGUNDA PASSADA (exceção p/ não gerar 2ª chamada só por sobra de vagas)
    # -------------------------------------------------------------------------
    # Regra: se, DEPOIS de alocar todos os classificados diretos, ainda sobraram
    # vagas na 1ª chamada, preenche-as JÁ AQUI pela lista de espera / cadeia de
    # remanejamento — a MESMA lógica da 2ª chamada (gerar_chamada_matricula),
    # SEM 'ignorar_classificados' (os classificados já foram alocados na 1ª
    # passada; quem resta na espera, inclusive os rebaixados para SO_AC após
    # hetero indeferida/ausente, pode entrar). Isso evita ter que gerar uma 2ª
    # chamada só para preencher as poucas vagas que sobraram. Os classificados
    # já convocados não são afetados.
    for v in resultado:
        if v["candidato"] is not None:
            continue  # vaga já preenchida na 1ª passada
        vaga = cur.execute("SELECT * FROM vaga WHERE id=?", (v["vaga_id"],)).fetchone()
        mod_inicial = vaga["modalidade_atual"]
        cadeia = [mod_inicial] + _cadeia_remanejamento(ordem, mod_inicial)
        escolhido = None
        mod_convocacao = None
        for i, mod in enumerate(cadeia):
            cand = _proximo_elegivel(conn, curso_id, mod, processo_id, chamada_id,
                                     vaga["id"], ja_convocados)  # sem ignorar_classificados
            if cand:
                escolhido = cand; mod_convocacao = mod
                if i > 0:
                    _log(conn, processo_id, chamada_id, None, vaga["id"], mod_inicial,
                         "REMANEJADA",
                         f"Vaga sobrou na 1ª chamada; remanejada de {mod_inicial} para {mod} "
                         f"para completar as vagas ainda na 1ª chamada (passo {i}).")
                break
            elif i < len(cadeia) - 1:
                _log(conn, processo_id, chamada_id, None, vaga["id"], mod,
                     "SEM_ELEGIVEL", f"Nenhum elegível em {mod}; tenta próxima modalidade.")
        if escolhido:
            ja_convocados.add(escolhido["id"])
            reserva = (mod_convocacao != "AC")
            cur.execute("""INSERT INTO convocacao
                (chamada_id, candidato_id, vaga_id, modalidade_convocacao)
                VALUES (?,?,?,?)""", (chamada_id, escolhido["id"], vaga["id"], mod_convocacao))
            cur.execute("""UPDATE elegibilidade SET situacao_atual='CONVOCADO',
                           ja_chamado_reserva = CASE WHEN ? THEN 1 ELSE ja_chamado_reserva END
                           WHERE candidato_id=?""", (reserva, escolhido["id"]))
            cur.execute("UPDATE vaga SET modalidade_atual=?, candidato_atual_id=? WHERE id=?",
                        (mod_convocacao, escolhido["id"], vaga["id"]))
            _log(conn, processo_id, chamada_id, escolhido["id"], vaga["id"], mod_convocacao,
                 "CONVOCADO",
                 f"1ª chamada (vaga remanescente): convocado por remanejamento em "
                 f"{mod_convocacao} ({_pos_fmt(escolhido, mod_convocacao)}).")
            # atualiza o item no resultado (a vaga agora está preenchida)
            v["candidato"] = escolhido["nome"]
            v["inscricao"] = escolhido["inscricao"]
            v["modalidade_convocacao"] = mod_convocacao

    conn.commit()
    conn.close()
    return {"chamada_id": chamada_id, "numero": n_ch, "curso_id": curso_id,
            "convocacoes": resultado}


# ----------------------------------------------------------------------------- 
# Utilidades de log
# ----------------------------------------------------------------------------- 
def _log(conn, processo_id, chamada_id, cand_id, vaga_id, modalidade, acao, motivo):
    conn.execute("""INSERT INTO log_decisao
        (processo_id, chamada_id, candidato_id, vaga_id, modalidade, acao, motivo, autor, criado_em)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (processo_id, chamada_id, cand_id, vaga_id, modalidade, acao, motivo,
         _autor_atual.get(), agora()))


def _pos(cand, modalidade):
    """Posição do candidato na lista da modalidade (ou None)."""
    return cand[f"pos_{modalidade.lower()}"]


def _pos_fmt(cand, modalidade):
    """Texto da posição para o log. Usa a posição na lista da modalidade quando
    existe; senão cai na posição geral (caso comum de quem a banca classificou em
    AC sem preencher a coluna da lista); se não houver nenhuma, diz 'sem posição'.
    Evita o antigo 'posição None'."""
    p = cand[f"pos_{modalidade.lower()}"]
    if p is not None:
        return f"posição {p}"
    try:
        pg = cand["posicao_geral"]
    except (KeyError, IndexError):
        pg = None
    if pg is not None:
        return f"posição geral {pg}"
    return "sem posição na lista"


# ----------------------------------------------------------------------------- 
# ETAPA 1 — Heteroidentificação (§8-§16)
# ----------------------------------------------------------------------------- 
def convocar_hetero(processo_id):
    """Convoca, numa única operação, os candidatos que precisam passar por
    verificação antes da matrícula (§9):
      - PPI (LB_PPI, LI_PPI) -> heteroidentificação;
      - Q  (LB_Q, LI_Q)      -> análise documental de pertencimento.

    Convoca todos os que FIGURAM nessas listas (classificados + lista de espera,
    ou seja, quem tem posição na coluna da modalidade). Cada convocação guarda em
    modalidade_convocacao o tipo de verificação ('PPI' ou 'Q'), para a tela
    separar as duas tabelas. As duas verificações compartilham o mesmo campo de
    resultado (resultado_hetero), pois o efeito de indeferido/ausente é idêntico.

    Convocada UMA ÚNICA VEZ. Para refazer, use excluir_hetero antes."""
    conn = get_conn()
    cur = conn.cursor()

    # trava: convocada só uma vez
    ja = cur.execute("""SELECT COUNT(*) n FROM chamada
                        WHERE processo_id=? AND tipo='HETERO'""", (processo_id,)).fetchone()["n"]
    if ja:
        conn.close()
        raise ValueError("A convocação para verificação (heteroidentificação e análise "
                         "documental) já foi feita para este processo. Para refazê-la, "
                         "exclua a convocação atual primeiro.")

    n_ch = _proximo_numero(conn, processo_id, "HETERO")
    cur.execute("INSERT INTO chamada (processo_id, numero, tipo, criado_em) VALUES (?,?,'HETERO',?)",
                (processo_id, n_ch, agora()))
    chamada_id = cur.lastrowid

    convocados = {"PPI": [], "Q": []}
    # Regra de convocação para a banca:
    #   convoca quem se INSCREVEU no grupo (modalidade_inscricao = PPI ou Q) E
    #   (foi CLASSIFICADO nesse grupo OU está em LISTA DE ESPERA).
    # Exclusões:
    #   - quem se inscreveu em PPI mas foi classificado em outra cota (vaga já
    #     garantida noutra cota; a condição PPI/Q não será usada);
    #   - AUSENTES e qualquer outra situação que não seja classificado nem lista
    #     de espera: ausente = desclassificado do processo, não entra na banca.
    grupos = [("PPI", MODALIDADES_PPI), ("Q", MODALIDADES_Q)]
    for tipo, mods in grupos:
        marks = ",".join("?" for _ in mods)
        # inscrito no grupo E (classificado no grupo OU em lista de espera)
        params = [processo_id] + list(mods) + list(mods)
        cands = cur.execute(f"""
            SELECT c.* FROM candidato c
            JOIN curso cu ON cu.id=c.curso_id
            WHERE cu.processo_id=?
              AND UPPER(c.modalidade_inscricao) IN ({marks})
              AND (
                    (UPPER(c.situacao_banca)='CLASSIFICADO'
                       AND UPPER(c.modalidade_classificacao) IN ({marks}))
                    OR UPPER(c.situacao_banca) LIKE '%ESPERA%'
                  )
            ORDER BY c.curso_id, c.posicao_geral""",
            params).fetchall()
        motivo = ("Convocado antecipadamente para heteroidentificação (PPI, §9)."
                  if tipo == "PPI" else
                  "Convocado para análise documental de pertencimento (Quilombola, §9).")
        for c in cands:
            cur.execute("""INSERT INTO convocacao
                (chamada_id, candidato_id, modalidade_convocacao) VALUES (?,?,?)""",
                (chamada_id, c["id"], tipo))
            cur.execute("UPDATE elegibilidade SET convocado_hetero=1 WHERE candidato_id=?",
                        (c["id"],))
            _log(conn, processo_id, chamada_id, c["id"], None, tipo, "CONVOCADO_HETERO", motivo)
            convocados[tipo].append(dict(c))

    conn.commit()
    conn.close()
    return {"chamada_id": chamada_id, "numero": n_ch,
            "convocados_ppi": convocados["PPI"], "convocados_q": convocados["Q"],
            "convocados": convocados["PPI"] + convocados["Q"]}


def _termo_verificacao(cand):
    """Devolve o termo correto conforme as listas em que o candidato figura:
    - só PPI  -> 'heteroidentificação'
    - só Q    -> 'análise documental'
    - ambos   -> 'heteroidentificação e análise documental'
    Usado nas mensagens do histórico para não chamar quilombola de PPI."""
    tem_ppi = any(cand[f"pos_{m.lower()}"] is not None for m in MODALIDADES_PPI)
    tem_q = any(cand[f"pos_{m.lower()}"] is not None for m in MODALIDADES_Q)
    if tem_ppi and tem_q:
        return "heteroidentificação e análise documental"
    if tem_q:
        return "análise documental"
    return "heteroidentificação"


def registrar_hetero(candidato_id, resultado):
    """Registra HOMOLOGADO | INDEFERIDO | AUSENTE e aplica efeitos (§12-§14).
    A mensagem do histórico usa o termo certo (heteroidentificação para PPI,
    análise documental para Q), conforme as listas do candidato.

    Trava de integridade: se o candidato JÁ tem resultado E o curso dele JÁ tem
    chamada de matrícula gerada, a alteração é recusada (mudar a verificação depois
    de publicar chamadas contradiria decisões já tomadas)."""
    resultado = resultado.upper()
    conn = get_conn()
    cur = conn.cursor()
    cand = cur.execute("SELECT * FROM candidato WHERE id=?", (candidato_id,)).fetchone()
    proc = cur.execute("SELECT cu.processo_id p FROM candidato c JOIN curso cu ON cu.id=c.curso_id WHERE c.id=?",
                       (candidato_id,)).fetchone()["p"]
    eleg = cur.execute("SELECT resultado_hetero FROM elegibilidade WHERE candidato_id=?",
                       (candidato_id,)).fetchone()

    # trava: candidato com resultado + curso com chamada -> não pode mais alterar
    if eleg and eleg["resultado_hetero"]:
        tem_chamada = cur.execute("""SELECT COUNT(*) n FROM chamada
            WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?""",
            (proc, cand["curso_id"])).fetchone()["n"]
        if tem_chamada:
            conn.close()
            raise ValueError("Não é possível alterar a verificação deste candidato: o "
                             "curso dele já tem chamada de matrícula gerada, e mudar o "
                             "resultado agora contradiria decisões já publicadas.")

    termo = _termo_verificacao(cand)
    termo_cap = termo[0].upper() + termo[1:]  # com inicial maiúscula para começo de frase

    cur.execute("UPDATE elegibilidade SET resultado_hetero=? WHERE candidato_id=?",
                (resultado, candidato_id))

    if resultado == "HOMOLOGADO":
        _log(conn, proc, None, candidato_id, None, "VERIFICACAO", "HETERO_HOMOLOGADO",
             f"{termo_cap}: condição deferida. Segue aguardando as listas em que é elegível (§12).")
    elif resultado in ("INDEFERIDO", "AUSENTE"):
        # §13/§14: bloqueia todas as cotas; mantém só AC se houver classificação em AC.
        so_ac = cand["pos_ac"] is not None
        cur.execute("""UPDATE elegibilidade
                       SET cotas_bloqueadas=1,
                           situacao_atual=CASE WHEN ? THEN 'SO_AC' ELSE 'INDEFERIDO' END
                       WHERE candidato_id=?""", (so_ac, candidato_id))
        motivo = (f"{termo_cap} " + resultado.lower() +
                  ": todas as cotas bloqueadas; " +
                  ("permanece somente na AC (§14)." if so_ac
                   else "sem posição em AC, sai do processo (§13)."))
        _log(conn, proc, None, candidato_id, None, "VERIFICACAO", f"HETERO_{resultado}", motivo)
    else:
        conn.rollback(); conn.close()
        raise ValueError("Resultado inválido.")

    conn.commit()
    conn.close()


def excluir_hetero(processo_id):
    """Desfaz a convocação de heteroidentificação inteira, para permitir refazê-la.

    Só é permitido enquanto a 1ª chamada de matrícula ainda NÃO foi gerada, porque
    a 1ª chamada usa o resultado da hetero; se ela já existe, refazer a hetero
    invalidaria as convocações feitas. Nesse caso, exclua antes a 1ª chamada.

    Reverte tudo: limpa resultado_hetero, desfaz os bloqueios de cota causados pela
    hetero (situações SO_AC / INDEFERIDO que vieram dela), e apaga as convocações,
    os logs e a chamada de hetero."""
    conn = get_conn()
    cur = conn.cursor()

    ch = cur.execute("""SELECT * FROM chamada WHERE processo_id=? AND tipo='HETERO'""",
                     (processo_id,)).fetchone()
    if not ch:
        conn.close()
        raise ValueError("Não há heteroidentificação convocada para excluir.")

    tem_matricula = cur.execute("""SELECT COUNT(*) n FROM chamada
                                   WHERE processo_id=? AND tipo='MATRICULA'""",
                                (processo_id,)).fetchone()["n"]
    if tem_matricula:
        conn.close()
        raise ValueError("Não é possível refazer a heteroidentificação porque a 1ª "
                         "chamada já foi gerada. Exclua a(s) chamada(s) de matrícula "
                         "primeiro.")

    # candidatos que passaram pela hetero -> limpar os efeitos
    cands = cur.execute("""SELECT candidato_id FROM convocacao WHERE chamada_id=?""",
                        (ch["id"],)).fetchall()
    for row in cands:
        cid = row["candidato_id"]
        # desfaz resultado da hetero e os bloqueios que ela pode ter causado.
        # Como nada de matrícula rodou ainda, é seguro voltar ao estado inicial.
        cur.execute("""UPDATE elegibilidade
                       SET resultado_hetero=NULL, convocado_hetero=0,
                           cotas_bloqueadas=0,
                           situacao_atual='AGUARDANDO'
                       WHERE candidato_id=?""", (cid,))

    cur.execute("DELETE FROM convocacao WHERE chamada_id=?", (ch["id"],))
    cur.execute("DELETE FROM log_decisao WHERE chamada_id=?", (ch["id"],))
    cur.execute("DELETE FROM chamada WHERE id=?", (ch["id"],))

    conn.commit()
    conn.close()
    return {"ok": True}


# ----------------------------------------------------------------------------- 
# Elegibilidade de um candidato para uma modalidade (as 10 verificações §43)
# ----------------------------------------------------------------------------- 
def elegivel_para(cand, eleg, modalidade):
    """Retorna (True, '') se o candidato pode ser convocado NESTA modalidade,
    ou (False, motivo) explicando por que não. Ordem = §43."""
    # (3) tem posição nessa lista?
    if _pos(cand, modalidade) is None:
        return False, f"Não figura na lista {modalidade}."
    # (8) já matriculado?
    if eleg["matriculado"]:
        return False, "Já está matriculado."
    # já convocado e aguardando resultado (não pode ser convocado de novo)
    if eleg["situacao_atual"] == "CONVOCADO":
        return False, "Já convocado; aguardando resultado da matrícula."
    # (9) situação impeditiva? ELIMINADO = perdeu na AC (ou em cota sem posição AC).
    if eleg["situacao_atual"] in ("ELIMINADO", "DESISTENTE", "INDEFERIDO",
                                   "MATRICULADO", "PERDEU_VAGA", "DESISTIU_APOS_INICIO"):
        return False, f"Situação impeditiva: {eleg['situacao_atual']}."
    # cotas bloqueadas (§13/§14/§19) — só AC passa
    if modalidade != "AC" and eleg["cotas_bloqueadas"]:
        return False, "Cotas bloqueadas; só pode ser convocado em AC."
    # (5)(6) heteroidentificação: se a modalidade é PPI, precisa estar homologado
    if modalidade in MODALIDADES_PPI:
        rh = eleg["resultado_hetero"]
        if rh is None:
            return False, "Heteroidentificação ainda não realizada para modalidade PPI."
        if rh != "HOMOLOGADO":
            return False, f"Heteroidentificação {rh.lower()}: inelegível em PPI."
    # (7) já chamado em reserva e esta é outra reserva? (§19)
    if modalidade != "AC" and eleg["ja_chamado_reserva"]:
        return False, "Já foi chamado por uma reserva; não pode outra reserva (§19)."
    return True, ""


# ----------------------------------------------------------------------------- 
# Buscar próximo elegível numa modalidade, seguindo a classificação (§24)
# ----------------------------------------------------------------------------- 
def _proximo_elegivel(conn, curso_id, modalidade, processo_id, chamada_id, vaga_id,
                      ja_convocados, ignorar_classificados=False):
    """Percorre a lista da modalidade por ordem de posição; devolve o 1º elegível.
    Registra no log cada candidato PULADO e o porquê.

    ignorar_classificados=True (usado só na 1ª chamada): pula quem a banca já
    CLASSIFICOU (esses têm vaga garantida e não podem ser 'roubados' por um
    remanejamento). Nas chamadas seguintes esse filtro é False, porque quem não
    matriculou já liberou a vaga e volta a concorrer pela fila normalmente."""
    cands = conn.execute(f"""
        SELECT c.*, e.* FROM candidato c
        JOIN elegibilidade e ON e.candidato_id=c.id
        WHERE c.curso_id=? AND c.pos_{modalidade.lower()} IS NOT NULL
        ORDER BY c.pos_{modalidade.lower()}""", (curso_id,)).fetchall()

    for c in cands:
        if c["id"] in ja_convocados:
            continue
        # na 1ª chamada, quem a banca classificou fica na vaga dele: não entra em remanejamento
        if ignorar_classificados and (c["situacao_banca"] or "").upper() == "CLASSIFICADO":
            continue
        ok, motivo = elegivel_para(c, c, modalidade)
        if ok:
            return c
        # Registra o PULADO na maioria dos casos, porque ele dá transparência por
        # chamada: deixa claro que a pessoa foi pulada por indeferimento, desistência,
        # cotas bloqueadas, hetero, etc. A ÚNICA exceção é quem JÁ FINALIZOU o
        # processo (matriculado ou eliminado): esses não voltam à fila, então repetir
        # 'pulado' a cada chamada só poluiria — o histórico deles já tem a matrícula/
        # eliminação que explica tudo.
        if not _finalizou_processo(c):
            _log(conn, processo_id, chamada_id, c["id"], vaga_id, modalidade,
                 "PULADO", f"Posição {_pos(c, modalidade)} em {modalidade}: {motivo}")
    return None


def _finalizou_processo(eleg):
    """True se o candidato já encerrou sua participação: matriculado ou eliminado.
    Esses não voltam à fila, então não geram log de 'pulado' nas chamadas seguintes.
    Demais impeditivos (indeferido, desistente) NÃO entram aqui: continuam sendo
    registrados a cada chamada, para a auditoria ficar clara."""
    sit = (eleg["situacao_atual"] or "").upper()
    return bool(eleg["matriculado"]) or sit in ("MATRICULADO", "ELIMINADO", "DESISTIU_APOS_INICIO")


# ----------------------------------------------------------------------------- 
# ETAPA 2 — Gerar uma chamada de matrícula (§17, §30, §43)
# ----------------------------------------------------------------------------- 
def _curso_tem_quem_convocar(conn, curso_id):
    """True se ALGUMA vaga aberta/liberada do curso ainda tem candidato elegível
    (considerando a cadeia de remanejamento). Usado para impedir a geração de
    chamadas vazias (2ª em diante): se ninguém pode ser convocado, não faz sentido
    criar a chamada."""
    vagas = conn.execute("""SELECT * FROM vaga
                           WHERE curso_id=? AND status IN ('ABERTA','LIBERADA')""",
                        (curso_id,)).fetchall()
    for v in vagas:
        if vaga_tem_elegivel(conn, v):
            return True
    return False


def gerar_chamada_matricula(processo_id, curso_id):
    """Gera a próxima chamada de matrícula de um CURSO. Para cada vaga
    ABERTA/LIBERADA do curso, encontra o próximo elegível na modalidade atual da
    vaga; se não houver, remaneja pela ordem vigente. Numeração por curso.

    Bloqueia se a chamada de matrícula ANTERIOR deste curso ainda tem convocado(s)
    sem resultado: não se gera a próxima antes de fechar a atual (senão o
    remanejamento partiria de um estado incompleto)."""
    conn = get_conn()
    cur = conn.cursor()
    ordem = get_ordem_vigente(conn)

    # trava: a última chamada de matrícula do curso precisa estar toda registrada
    ult = cur.execute("""SELECT id, numero FROM chamada
                         WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?
                         ORDER BY numero DESC LIMIT 1""",
                      (processo_id, curso_id)).fetchone()
    if ult:
        pend = cur.execute("""SELECT COUNT(*) n FROM convocacao
                              WHERE chamada_id=? AND resultado IS NULL""",
                           (ult["id"],)).fetchone()["n"]
        if pend:
            conn.close()
            raise ValueError(f"A {ult['numero']}ª chamada deste curso ainda tem "
                             f"{pend} candidato(s) sem resultado registrado. Registre "
                             f"todos (homologar, indeferir, não compareceu ou desistente) "
                             f"antes de gerar a próxima chamada.")

    # trava: não gerar chamada vazia (ninguém elegível para nenhuma vaga livre)
    if not _curso_tem_quem_convocar(conn, curso_id):
        conn.close()
        raise ValueError("Não há candidatos elegíveis para nenhuma vaga livre deste "
                         "curso. A lista de espera esgotou; não é possível gerar uma "
                         "nova chamada.")

    n_ch = _proximo_numero(conn, processo_id, "MATRICULA", curso_id)
    cur.execute("INSERT INTO chamada (processo_id, curso_id, numero, tipo, criado_em) VALUES (?,?,?,'MATRICULA',?)",
                (processo_id, curso_id, n_ch, agora()))
    chamada_id = cur.lastrowid

    vagas = cur.execute("""
        SELECT v.* FROM vaga v
        WHERE v.curso_id=? AND v.status IN ('ABERTA','LIBERADA')
        ORDER BY v.id""", (curso_id,)).fetchall()

    ja_convocados = set()  # evita convocar o mesmo candidato para 2 vagas na mesma chamada
    resultado = []

    for v in vagas:
        curso_id = v["curso_id"]
        mod_inicial = v["modalidade_atual"]
        cadeia = [mod_inicial] + _cadeia_remanejamento(ordem, mod_inicial)
        escolhido = None
        mod_convocacao = None

        for i, mod in enumerate(cadeia):
            cand = _proximo_elegivel(conn, curso_id, mod, processo_id, chamada_id,
                                     v["id"], ja_convocados)
            if cand:
                escolhido = cand
                mod_convocacao = mod
                if i > 0:
                    _log(conn, processo_id, chamada_id, None, v["id"], mod_inicial,
                         "REMANEJADA",
                         f"Sem elegível em {mod_inicial}; remanejada para {mod} (passo {i}).")
                break
            elif i < len(cadeia) - 1:
                _log(conn, processo_id, chamada_id, None, v["id"], mod,
                     "SEM_ELEGIVEL", f"Nenhum elegível em {mod}; tenta próxima modalidade.")

        if escolhido:
            ja_convocados.add(escolhido["id"])
            reserva = (mod_convocacao != "AC")
            cur.execute("""INSERT INTO convocacao
                (chamada_id, candidato_id, vaga_id, modalidade_convocacao)
                VALUES (?,?,?,?)""",
                (chamada_id, escolhido["id"], v["id"], mod_convocacao))
            cur.execute("""UPDATE elegibilidade SET situacao_atual='CONVOCADO',
                           ja_chamado_reserva = CASE WHEN ? THEN 1 ELSE ja_chamado_reserva END
                           WHERE candidato_id=?""", (reserva, escolhido["id"]))
            cur.execute("UPDATE vaga SET modalidade_atual=?, candidato_atual_id=? WHERE id=?",
                        (mod_convocacao, escolhido["id"], v["id"]))
            _log(conn, processo_id, chamada_id, escolhido["id"], v["id"], mod_convocacao,
                 "CONVOCADO",
                 f"Convocado como {mod_convocacao} ({_pos_fmt(escolhido, mod_convocacao)}). "
                 + ("Reserva de vaga (§19)." if reserva else "Ampla Concorrência (§18)."))
            resultado.append({
                "vaga_id": v["id"], "candidato": escolhido["nome"],
                "inscricao": escolhido["inscricao"],
                "modalidade_original": v["modalidade_original"],
                "modalidade_convocacao": mod_convocacao,
            })
        else:
            _log(conn, processo_id, chamada_id, None, v["id"], mod_inicial,
                 "VAGA_NAO_PREENCHIDA",
                 f"Esgotada a cadeia de remanejamento a partir de {mod_inicial}: sem elegível.")
            resultado.append({
                "vaga_id": v["id"], "candidato": None,
                "modalidade_original": v["modalidade_original"],
                "modalidade_convocacao": None,
            })

    conn.commit()
    conn.close()
    return {"chamada_id": chamada_id, "numero": n_ch, "curso_id": curso_id,
            "convocacoes": resultado}


# ----------------------------------------------------------------------------- 
# ETAPA 2b (alternativa) — Chamada por CONSULTA DE INTERESSE (2ª em diante)
#
# Fluxo interativo: a chamada nasce "em montagem". Para cada vaga aberta, o
# próximo elegível entra como EM_CONSULTA (você vai perguntar a ele). Você marca
# "tem interesse" (vira convocado normal) ou "desistiu" (sai do processo e o
# próximo da fila daquela vaga entra em consulta). No fim, publica a chamada.
# ----------------------------------------------------------------------------- 
def _proxima_consulta_para_vaga(conn, cur, v, processo_id, chamada_id, ordem, ja_usados):
    """Acha o próximo elegível para a vaga (seguindo a cadeia de remanejamento a
    partir da modalidade atual) e cria uma convocação EM_CONSULTA para ele.
    Retorna o candidato escolhido (ou None se a fila esgotou). Não altera o estado
    do candidato ainda (ele só vira CONVOCADO quando confirmar interesse)."""
    mod_inicial = v["modalidade_atual"]
    cadeia = [mod_inicial] + _cadeia_remanejamento(ordem, mod_inicial)
    for i, mod in enumerate(cadeia):
        cand = _proximo_elegivel(conn, v["curso_id"], mod, processo_id, chamada_id,
                                 v["id"], ja_usados)
        if cand:
            ja_usados.add(cand["id"])
            cur.execute("""INSERT INTO convocacao
                (chamada_id, candidato_id, vaga_id, modalidade_convocacao, resultado)
                VALUES (?,?,?,?, 'EM_CONSULTA')""",
                (chamada_id, cand["id"], v["id"], mod))
            if i > 0:
                _log(conn, processo_id, chamada_id, None, v["id"], mod_inicial,
                     "REMANEJADA",
                     f"Sem elegível em {mod_inicial}; consulta remanejada para {mod} (passo {i}).")
            _log(conn, processo_id, chamada_id, cand["id"], v["id"], mod,
                 "EM_CONSULTA",
                 f"Em consulta de interesse em {mod} ({_pos_fmt(cand, mod)}).")
            return cand, mod
    return None, None


def iniciar_montagem_chamada(processo_id, curso_id):
    """Cria a próxima chamada de matrícula de um curso EM MONTAGEM (fluxo de
    consulta). Para cada vaga aberta, coloca o próximo elegível em consulta.
    Só vale da 2ª chamada em diante (a 1ª é sempre gerada de uma vez)."""
    conn = get_conn()
    cur = conn.cursor()
    ordem = get_ordem_vigente(conn)

    # precisa existir 1ª chamada (este fluxo é só da 2ª em diante)
    tem_1a = cur.execute("""SELECT COUNT(*) n FROM chamada
                           WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?""",
                        (processo_id, curso_id)).fetchone()["n"]
    if not tem_1a:
        conn.close()
        raise ValueError("A 1ª chamada deste curso ainda não foi gerada. A consulta de "
                         "interesse vale só a partir da 2ª chamada.")

    # trava: a última chamada precisa estar toda registrada (nada em aberto/consulta)
    ult = cur.execute("""SELECT id, numero, em_montagem FROM chamada
                         WHERE processo_id=? AND tipo='MATRICULA' AND curso_id=?
                         ORDER BY numero DESC LIMIT 1""",
                      (processo_id, curso_id)).fetchone()
    if ult:
        if ult["em_montagem"]:
            conn.close()
            raise ValueError(f"A {ult['numero']}ª chamada deste curso ainda está em "
                             f"montagem. Publique-a antes de iniciar outra.")
        pend = cur.execute("""SELECT COUNT(*) n FROM convocacao
                              WHERE chamada_id=? AND resultado IS NULL""",
                           (ult["id"],)).fetchone()["n"]
        if pend:
            conn.close()
            raise ValueError(f"A {ult['numero']}ª chamada deste curso ainda tem "
                             f"{pend} candidato(s) sem resultado. Feche-a antes.")

    # trava: não iniciar montagem vazia (ninguém elegível para nenhuma vaga livre)
    if not _curso_tem_quem_convocar(conn, curso_id):
        conn.close()
        raise ValueError("Não há candidatos elegíveis para nenhuma vaga livre deste "
                         "curso. A lista de espera esgotou; não é possível iniciar uma "
                         "nova chamada.")

    n_ch = _proximo_numero(conn, processo_id, "MATRICULA", curso_id)
    cur.execute("""INSERT INTO chamada (processo_id, curso_id, numero, tipo, em_montagem, criado_em)
                   VALUES (?,?,?,'MATRICULA',1,?)""", (processo_id, curso_id, n_ch, agora()))
    chamada_id = cur.lastrowid

    vagas = cur.execute("""SELECT v.* FROM vaga v
                          WHERE v.curso_id=? AND v.status IN ('ABERTA','LIBERADA')
                          ORDER BY v.id""", (curso_id,)).fetchall()
    ja_usados = set()
    for v in vagas:
        _proxima_consulta_para_vaga(conn, cur, v, processo_id, chamada_id, ordem, ja_usados)

    conn.commit()
    conn.close()
    return {"chamada_id": chamada_id, "numero": n_ch, "curso_id": curso_id}


def consulta_responder(convocacao_id, resposta, termo_link=None):
    """Responde a consulta de um candidato EM_CONSULTA.
    resposta = 'INTERESSE'      -> vira convocado normal (resultado NULL, CONVOCADO);
    resposta = 'NAO_RESPONDEU'  -> também vira convocado (ocupa a vaga): sem o termo
                                  formal de desistência não se pode tirá-lo. Muda só o
                                  registro no histórico. NÃO puxa o próximo;
    resposta = 'DESISTIU'       -> desistência total (sai de cota E AC), e o próximo da
                                  fila daquela vaga entra em consulta."""
    resposta = resposta.upper()
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    if conv["resultado"] != "EM_CONSULTA":
        conn.close(); raise ValueError("Esta convocação não está em consulta.")
    ch = cur.execute("SELECT * FROM chamada WHERE id=?", (conv["chamada_id"],)).fetchone()
    if not ch["em_montagem"]:
        conn.close(); raise ValueError("Esta chamada já foi publicada.")
    proc = ch["processo_id"]
    cand_id = conv["candidato_id"]
    vaga_id = conv["vaga_id"]
    mod = conv["modalidade_convocacao"]

    if resposta in ("INTERESSE", "NAO_RESPONDEU"):
        # ambos convocam o candidato (ocupa a vaga). "Não respondeu" não pode ser
        # retirado sem termo formal de desistência, então é convocado igual. A
        # diferença é só o motivo registrado e um marcador temporário ('CONVOCADO_NR')
        # que faz a tela mostrar 'Não respondeu (convocado)' durante a montagem.
        # Na publicação, esse marcador vira convocado normal (resultado NULL).
        reserva = (mod != "AC")
        marca = "CONVOCADO_NR" if resposta == "NAO_RESPONDEU" else None
        cur.execute("UPDATE convocacao SET resultado=? WHERE id=?", (marca, convocacao_id))
        cur.execute("""UPDATE elegibilidade SET situacao_atual='CONVOCADO',
                       ja_chamado_reserva = CASE WHEN ? THEN 1 ELSE ja_chamado_reserva END
                       WHERE candidato_id=?""", (reserva, cand_id))
        cur.execute("UPDATE vaga SET modalidade_atual=?, candidato_atual_id=? WHERE id=?",
                    (mod, cand_id, vaga_id))
        if resposta == "INTERESSE":
            motivo = (f"Consultado e MANIFESTOU INTERESSE: convocado em {mod} "
                      f"({_pos_cand_fmt(cur, cand_id, mod)}).")
        else:
            motivo = (f"Consultado e NÃO RESPONDEU ao contato. Convocado em {mod} mesmo "
                      f"assim ({_pos_cand_fmt(cur, cand_id, mod)}): sem termo formal "
                      f"de desistência, não pode ser retirado da vaga.")
        _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "CONVOCADO", motivo)
        conn.commit(); conn.close()
        return {"ok": True, "resposta": resposta}

    elif resposta == "DESISTIU":
        # desistência TOTAL: sai de cota E AC, não é mais chamado (tratamento próprio,
        # mais radical que a falha em cota). Marca a convocação como DESISTENTE.
        # O termo (link externo) pode vir agora ou ser preenchido depois.
        cur.execute("UPDATE convocacao SET resultado='DESISTENTE', termo_link=? WHERE id=?",
                    (termo_link or None, convocacao_id))
        cur.execute("""UPDATE elegibilidade
                       SET situacao_atual='DESISTENTE', cotas_bloqueadas=1
                       WHERE candidato_id=?""", (cand_id,))
        termo_txt = " Termo registrado." if termo_link else " Termo de desistência pendente."
        _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "DESISTENTE",
             "Consultado e DESISTIU da vaga. Desiste de todas as listas, inclusive AC: "
             "sai do processo e não será mais convocado." + termo_txt)
        # puxa o próximo da fila daquela vaga para consulta
        v = cur.execute("SELECT * FROM vaga WHERE id=?", (vaga_id,)).fetchone()
        ordem = get_ordem_vigente(conn)
        # candidatos já usados nesta chamada (para não repetir)
        usados = set(r["candidato_id"] for r in cur.execute(
            "SELECT candidato_id FROM convocacao WHERE chamada_id=?", (conv["chamada_id"],)).fetchall())
        prox, prox_mod = _proxima_consulta_para_vaga(conn, cur, v, proc, conv["chamada_id"], ordem, usados)
        conn.commit(); conn.close()
        return {"ok": True, "resposta": "DESISTIU",
                "proximo": (prox["nome"] if prox else None)}
    else:
        conn.close(); raise ValueError("Resposta inválida (use INTERESSE ou DESISTIU).")


def desistir_na_montagem(convocacao_id, termo_link=None):
    """Marca como DESISTENTE um candidato JÁ CONVOCADO numa chamada EM MONTAGEM e
    puxa o próximo elegvel para aquela vaga (em consulta).

    Serve para o caso de desistência formalizada antes de publicar a chamada —
    inclusive na 1ª chamada, que agora nasce em montagem. Diferente de
    consulta_responder (que exige o estado EM_CONSULTA), aqui a convocação está
    como convocado normal (resultado NULL) ou 'não respondeu' (CONVOCADO_NR).

    O próximo é buscado por _proxima_consulta_para_vaga, que usa elegivel_para e,
    portanto, respeita a regra de heteroidentificação (um PPI não homologado nunca
    entra numa vaga PPI)."""
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    ch = cur.execute("SELECT * FROM chamada WHERE id=?", (conv["chamada_id"],)).fetchone()
    if not ch["em_montagem"]:
        conn.close(); raise ValueError("Esta chamada já foi publicada; não dá para "
                                       "marcar desistência por aqui.")
    # aceita convocado normal (NULL) ou 'não respondeu'; EM_CONSULTA usa consulta_responder
    if conv["resultado"] not in (None, "CONVOCADO_NR"):
        conn.close(); raise ValueError("Só é possível marcar desistência de um convocado "
                                       "ativo desta chamada.")
    proc = ch["processo_id"]
    cand_id = conv["candidato_id"]
    vaga_id = conv["vaga_id"]
    mod = conv["modalidade_convocacao"]

    cur.execute("UPDATE convocacao SET resultado='DESISTENTE', termo_link=? WHERE id=?",
                (termo_link or None, convocacao_id))
    cur.execute("""UPDATE elegibilidade
                   SET situacao_atual='DESISTENTE', cotas_bloqueadas=1
                   WHERE candidato_id=?""", (cand_id,))
    termo_txt = " Termo registrado." if termo_link else " Termo de desistência pendente."
    _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "DESISTENTE",
         "Desistência formalizada antes da publicação. Desiste de todas as listas, "
         "inclusive AC: sai do processo e não será mais convocado." + termo_txt)
    # libera a vaga e puxa o próximo elegvel para consulta
    v = cur.execute("SELECT * FROM vaga WHERE id=?", (vaga_id,)).fetchone()
    ordem = get_ordem_vigente(conn)
    usados = set(r["candidato_id"] for r in cur.execute(
        "SELECT candidato_id FROM convocacao WHERE chamada_id=?",
        (conv["chamada_id"],)).fetchall())
    prox, prox_mod = _proxima_consulta_para_vaga(conn, cur, v, proc, conv["chamada_id"],
                                                 ordem, usados)
    conn.commit(); conn.close()
    return {"ok": True, "proximo": (prox["nome"] if prox else None)}


def salvar_termo_link(convocacao_id, link):
    """Grava (ou atualiza) o link externo do termo de desistência numa convocação
    já marcada como DESISTENTE. Um link vazio limpa o campo (volta a 'pendente')."""
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    if conv["resultado"] != "DESISTENTE":
        conn.close(); raise ValueError("O termo de desistência só se aplica a quem desistiu.")
    link = (link or "").strip() or None
    proc = cur.execute("""SELECT cu.processo_id p FROM candidato c
                          JOIN curso cu ON cu.id=c.curso_id WHERE c.id=?""",
                       (conv["candidato_id"],)).fetchone()["p"]
    cur.execute("UPDATE convocacao SET termo_link=? WHERE id=?", (link, convocacao_id))
    _log(conn, proc, conv["chamada_id"], conv["candidato_id"], conv["vaga_id"],
         conv["modalidade_convocacao"], "CORRECAO",
         ("Link do termo de desistência registrado." if link
          else "Link do termo de desistência removido (voltou a pendente)."))
    conn.commit(); conn.close()
    return {"ok": True, "termo_link": link}


def consulta_desfazer(convocacao_id):
    """Desfaz uma resposta dada durante a montagem (interesse ou desistência),
    voltando o candidato para EM_CONSULTA. Só vale enquanto a chamada está em
    montagem. Se a resposta foi DESISTIU e já havia puxado um próximo em consulta
    para a mesma vaga, esse próximo é removido (a vaga volta ao candidato desfeito)."""
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    ch = cur.execute("SELECT * FROM chamada WHERE id=?", (conv["chamada_id"],)).fetchone()
    if not ch["em_montagem"]:
        conn.close(); raise ValueError("Esta chamada já foi publicada; use Corrigir.")
    if conv["resultado"] == "EM_CONSULTA":
        conn.close(); raise ValueError("Esta consulta ainda não foi respondida.")
    proc = ch["processo_id"]
    cand_id = conv["candidato_id"]
    vaga_id = conv["vaga_id"]
    mod = conv["modalidade_convocacao"]
    resultado_antes = conv["resultado"]

    # O candidato veio de uma CONSULTA (2ª chamada em diante, ou próximo puxado) ou
    # foi CONVOCADO DIRETO (titular da 1ª chamada)? Se há um log EM_CONSULTA dele
    # nesta chamada, veio de consulta e deve voltar a EM_CONSULTA ao desfazer; se
    # não há, era convocado direto e deve voltar a convocado normal (resultado NULL).
    veio_de_consulta = cur.execute(
        """SELECT COUNT(*) n FROM log_decisao
           WHERE candidato_id=? AND chamada_id=? AND acao='EM_CONSULTA'""",
        (cand_id, conv["chamada_id"])).fetchone()["n"] > 0
    estado_volta = "EM_CONSULTA" if veio_de_consulta else None

    # Convocado direto da 1ª chamada que não fez nada (NULL e nunca veio de consulta):
    # não há resposta a desfazer. Para tirá-lo, use 'Marcar desistência'.
    if resultado_antes is None and not veio_de_consulta:
        conn.close()
        raise ValueError("Este candidato foi convocado diretamente e não tem resposta a "
                         "desfazer. Para retirá-lo, marque a desistência.")

    if resultado_antes == "DESISTENTE":
        # remove o próximo que foi puxado para esta vaga ao desistir (se houver).
        # Ele está EM_CONSULTA, na mesma vaga, e foi criado depois desta convocação.
        prox = cur.execute("""SELECT * FROM convocacao
                              WHERE chamada_id=? AND vaga_id=? AND resultado='EM_CONSULTA'
                              AND id>?""", (conv["chamada_id"], vaga_id, convocacao_id)).fetchone()
        if prox:
            cur.execute("DELETE FROM convocacao WHERE id=?", (prox["id"],))
            cur.execute("DELETE FROM log_decisao WHERE candidato_id=? AND chamada_id=? AND acao='EM_CONSULTA'",
                        (prox["candidato_id"], conv["chamada_id"]))
        # desfaz a desistência do candidato
        cur.execute("""UPDATE elegibilidade SET situacao_atual=?, cotas_bloqueadas=0
                       WHERE candidato_id=?""",
                    ("AGUARDANDO" if veio_de_consulta else "CONVOCADO", cand_id))
        # se era convocado direto (1ª chamada), ele reassume a vaga
        if not veio_de_consulta:
            cur.execute("UPDATE vaga SET modalidade_atual=?, candidato_atual_id=? WHERE id=?",
                        (mod, cand_id, vaga_id))
    else:
        # era INTERESSE ou convocado direto sem desistência: desfaz a ocupação.
        # Só volta a AGUARDANDO quem veio de consulta; convocado direto não tem
        # "desfazer" de interesse (ele nunca respondeu consulta), mas tratamos por segurança.
        cur.execute("""UPDATE elegibilidade SET situacao_atual=?
                       WHERE candidato_id=?""",
                    ("AGUARDANDO" if veio_de_consulta else "CONVOCADO", cand_id))
        if veio_de_consulta:
            cur.execute("UPDATE vaga SET candidato_atual_id=NULL WHERE id=?", (vaga_id,))

    # a convocação volta ao estado de origem (consulta ou convocado direto)
    cur.execute("UPDATE convocacao SET resultado=? WHERE id=?", (estado_volta, convocacao_id))
    destino_txt = "volta a consulta" if veio_de_consulta else "volta a convocado"
    _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "CORRECAO",
         f"Resposta '{resultado_antes}' desfeita durante a montagem; {destino_txt}.")
    conn.commit(); conn.close()
    return {"ok": True}


def publicar_chamada(chamada_id):
    """Fecha a montagem: a chamada vira oficial. Exige que NÃO haja ninguém ainda
    EM_CONSULTA (toda consulta precisa ter sido respondida). As convocações com
    interesse (resultado NULL) seguem como convocados aguardando matrícula."""
    conn = get_conn()
    cur = conn.cursor()
    ch = cur.execute("SELECT * FROM chamada WHERE id=?", (chamada_id,)).fetchone()
    if not ch:
        conn.close(); raise ValueError("Chamada não encontrada.")
    if not ch["em_montagem"]:
        conn.close(); raise ValueError("Esta chamada já foi publicada.")
    pendentes = cur.execute("""SELECT COUNT(*) n FROM convocacao
                              WHERE chamada_id=? AND resultado='EM_CONSULTA'""",
                            (chamada_id,)).fetchone()["n"]
    if pendentes:
        conn.close()
        raise ValueError(f"Ainda há {pendentes} candidato(s) em consulta. Responda "
                         f"todas (interesse ou desistência) antes de publicar.")
    # os 'não respondeu' (CONVOCADO_NR) viram convocados normais (resultado NULL)
    # na publicação: a distinção só valia durante a montagem.
    cur.execute("UPDATE convocacao SET resultado=NULL WHERE chamada_id=? AND resultado='CONVOCADO_NR'",
                (chamada_id,))
    # mantém o DESISTENTE registrado (é histórico importantíssimo da vaga).
    cur.execute("UPDATE chamada SET em_montagem=0 WHERE id=?", (chamada_id,))
    conn.commit(); conn.close()
    return {"ok": True, "numero": ch["numero"]}


def _pos_cand(cur, cand_id, modalidade):
    """Posição do candidato numa modalidade (consulta ao banco por id)."""
    c = cur.execute(f"SELECT pos_{modalidade.lower()} p FROM candidato WHERE id=?",
                    (cand_id,)).fetchone()
    return c["p"] if c else None


def _pos_cand_fmt(cur, cand_id, modalidade):
    """Como _pos_fmt, mas buscando por id no banco. Usa a posição na lista; senão
    a posição geral; senão 'sem posição'. Evita 'posição None' no log."""
    c = cur.execute(f"SELECT pos_{modalidade.lower()} p, posicao_geral pg FROM candidato "
                    f"WHERE id=?", (cand_id,)).fetchone()
    if not c:
        return "sem posição na lista"
    if c["p"] is not None:
        return f"posição {c['p']}"
    if c["pg"] is not None:
        return f"posição geral {c['pg']}"
    return "sem posição na lista"


def salvar_termo_desistencia(convocacao_id, link):
    """Salva (ou atualiza, ou remove) o link do termo de desistência numa
    convocação marcada como DESISTENTE. O link é externo (Google Drive etc.):
    o sistema guarda só a URL, não o arquivo. Passar link vazio remove o termo."""
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    if conv["resultado"] != "DESISTENTE":
        conn.close()
        raise ValueError("O termo de desistência só se aplica a uma convocação marcada "
                         "como desistente.")
    link = (link or "").strip()
    # validação simples: se preenchido, deve parecer uma URL
    if link and not (link.startswith("http://") or link.startswith("https://")):
        conn.close()
        raise ValueError("O link deve começar com http:// ou https:// (cole o endereço "
                         "completo do documento no Drive, por exemplo).")
    cur.execute("UPDATE convocacao SET termo_link=? WHERE id=?",
                (link or None, convocacao_id))
    proc = cur.execute("""SELECT cu.processo_id p FROM candidato c
                          JOIN curso cu ON cu.id=c.curso_id WHERE c.id=?""",
                       (conv["candidato_id"],)).fetchone()["p"]
    acao_txt = ("Termo de desistência anexado (link externo)." if link
                else "Link do termo de desistência removido.")
    _log(conn, proc, conv["chamada_id"], conv["candidato_id"], conv["vaga_id"],
         conv["modalidade_convocacao"], "TERMO", acao_txt)
    conn.commit(); conn.close()
    return {"ok": True, "termo_link": link or None}


# ----------------------------------------------------------------------------- 
# ETAPA 3 — Registrar resultado da matrícula (§20-§22)
# ----------------------------------------------------------------------------- 
def registrar_matricula(convocacao_id, resultado):
    """resultado: HOMOLOGADO | INDEFERIDO | NAO_COMPARECEU | NAO_REALIZOU | DESISTENTE."""
    resultado = resultado.upper()
    conn = get_conn()
    cur = conn.cursor()
    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        conn.close(); raise ValueError("Convocação não encontrada.")
    proc = cur.execute("""SELECT cu.processo_id p FROM candidato c
                          JOIN curso cu ON cu.id=c.curso_id WHERE c.id=?""",
                       (conv["candidato_id"],)).fetchone()["p"]
    cand_id = conv["candidato_id"]
    vaga_id = conv["vaga_id"]
    mod = conv["modalidade_convocacao"]

    # snapshot do estado ANTES de aplicar efeitos (para permitir correção depois)
    eleg_antes = cur.execute("SELECT situacao_atual FROM elegibilidade WHERE candidato_id=?",
                             (cand_id,)).fetchone()
    vaga_antes = cur.execute("SELECT status, modalidade_atual, modalidade_ultima_matricula FROM vaga WHERE id=?",
                             (vaga_id,)).fetchone()
    cur.execute("""UPDATE convocacao SET snap_situacao=?, snap_vaga_status=?,
                   snap_vaga_mod_atual=?, snap_vaga_mod_ultima=? WHERE id=?""",
                (eleg_antes["situacao_atual"], vaga_antes["status"],
                 vaga_antes["modalidade_atual"], vaga_antes["modalidade_ultima_matricula"],
                 convocacao_id))

    cur.execute("UPDATE convocacao SET resultado=? WHERE id=?", (resultado, convocacao_id))

    if resultado == "HOMOLOGADO":
        # §20: ocupa a vaga; modalidade vigente da vaga = modalidade da matrícula (§35).
        cur.execute("""UPDATE elegibilidade SET matriculado=1, situacao_atual='MATRICULADO',
                       modalidade_matricula=? WHERE candidato_id=?""", (mod, cand_id))
        cur.execute("""UPDATE vaga SET preenchida=1, status='PREENCHIDA',
                       modalidade_atual=?, modalidade_ultima_matricula=?,
                       candidato_atual_id=? WHERE id=?""",
                    (mod, mod, cand_id, vaga_id))
        _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "MATRICULADO",
             f"Matrícula homologada em {mod}. Vaga passa a vigorar como {mod} (§35).")
    else:
        # QUALQUER falha (não compareceu, indeferido, não realizou, desistente) tem
        # o mesmo efeito; o efeito depende só da MODALIDADE da convocação:
        #   - falha em COTA  -> bloqueia todas as cotas; permanece na AC se tiver
        #                       posição em AC (§19/§21). Não é o fim do processo.
        #   - falha em AC    -> terminal: perde a vaga e SAI do processo.
        # Falhas terminais/relevantes: NAO_COMPARECEU, NAO_REALIZOU, DESISTENTE, INDEFERIDO.
        cur.execute("UPDATE vaga SET candidato_atual_id=NULL, status='ABERTA' WHERE id=?",
                    (vaga_id,))
        rot = {"NAO_COMPARECEU": "não compareceu",
               "NAO_REALIZOU": "não realizou a matrícula",
               "DESISTENTE": "desistiu",
               "INDEFERIDO": "foi indeferido"}.get(resultado, resultado.lower())

        if mod == "AC":
            # Falhou na Ampla Concorrência: eliminado de todo o processo.
            eleg = cur.execute("SELECT cotas_bloqueadas FROM elegibilidade WHERE candidato_id=?",
                               (cand_id,)).fetchone()
            ja_bloqueado = eleg["cotas_bloqueadas"] == 1
            cur.execute("""UPDATE elegibilidade SET situacao_atual='ELIMINADO',
                           cotas_bloqueadas=1 WHERE candidato_id=?""", (cand_id,))
            if not ja_bloqueado:
                cur.execute("UPDATE convocacao SET bloqueou_cotas=1 WHERE id=?", (convocacao_id,))
            _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "ELIMINADO",
                 f"Convocado em AC e {rot}: perde a vaga e sai do processo. "
                 f"Não será convocado em nenhuma outra lista.")
        else:
            # Falhou em cota: bloqueia todas as cotas; segue só na AC se tiver posição.
            cand = cur.execute("SELECT * FROM candidato WHERE id=?", (cand_id,)).fetchone()
            eleg = cur.execute("SELECT cotas_bloqueadas FROM elegibilidade WHERE candidato_id=?",
                               (cand_id,)).fetchone()
            ja_bloqueado = eleg["cotas_bloqueadas"] == 1
            so_ac = cand["pos_ac"] is not None
            cur.execute("""UPDATE elegibilidade SET cotas_bloqueadas=1,
                           situacao_atual=CASE WHEN ? THEN 'SO_AC' ELSE 'ELIMINADO' END
                           WHERE candidato_id=?""", (so_ac, cand_id))
            if not ja_bloqueado:
                cur.execute("UPDATE convocacao SET bloqueou_cotas=1 WHERE id=?", (convocacao_id,))
            _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, mod, "FALHA_COTA",
                 f"Convocado em {mod} (reserva) e {rot}: todas as cotas bloqueadas; "
                 + ("permanece somente na AC (§21)." if so_ac
                    else "sem posição em AC, sai do processo."))

    conn.commit()
    conn.close()


# ----------------------------------------------------------------------------- 
# CORREÇÃO — desfazer o resultado de uma convocação, revertendo efeitos (cascata)
# ----------------------------------------------------------------------------- 
def pode_corrigir(conn, convocacao_id):
    """Só permite corrigir se a convocação pertence à ÚLTIMA chamada de matrícula
    do processo e nenhuma chamada posterior foi gerada. Retorna (bool, motivo)."""
    conv = conn.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    if not conv:
        return False, "Convocação não encontrada."
    if conv["resultado"] is None:
        return False, "Esta convocação ainda não tem resultado registrado."
    ch = conn.execute("SELECT * FROM chamada WHERE id=?", (conv["chamada_id"],)).fetchone()
    # a "última chamada" agora é por CURSO (as chamadas são numeradas por curso)
    ultima = conn.execute("""SELECT MAX(numero) n FROM chamada
                             WHERE processo_id=? AND tipo='MATRICULA'
                             AND curso_id IS ?""",
                          (ch["processo_id"], ch["curso_id"])).fetchone()["n"]
    if ch["numero"] != ultima:
        return False, (f"Só é possível corrigir a chamada mais recente "
                       f"({ultima}ª). Esta é a {ch['numero']}ª e já foi selada por "
                       f"chamadas posteriores.")
    return True, ""


def corrigir_convocacao(convocacao_id):
    """Desfaz o resultado registrado, revertendo TODOS os efeitos em cascata,
    e devolve a convocação para 'Aguardando'. Preserva o log (registra a correção)."""
    conn = get_conn()
    cur = conn.cursor()

    ok, motivo = pode_corrigir(conn, convocacao_id)
    if not ok:
        conn.close()
        raise ValueError(motivo)

    conv = cur.execute("SELECT * FROM convocacao WHERE id=?", (convocacao_id,)).fetchone()
    proc = cur.execute("""SELECT cu.processo_id p FROM candidato c
                          JOIN curso cu ON cu.id=c.curso_id WHERE c.id=?""",
                       (conv["candidato_id"],)).fetchone()["p"]
    cand_id = conv["candidato_id"]
    vaga_id = conv["vaga_id"]
    resultado_errado = conv["resultado"]

    # 1) Reverter estado do CANDIDATO
    #    - desfaz matrícula (se homologou)
    #    - desfaz bloqueio de cotas SE foi esta convocação que bloqueou
    cur.execute("""UPDATE elegibilidade
                   SET matriculado=0, modalidade_matricula=NULL,
                       situacao_atual=?
                   WHERE candidato_id=?""",
                (conv["snap_situacao"] or "CONVOCADO", cand_id))
    if conv["bloqueou_cotas"]:
        cur.execute("UPDATE elegibilidade SET cotas_bloqueadas=0 WHERE candidato_id=?",
                    (cand_id,))

    # 2) Reverter estado da VAGA ao snapshot (antes do resultado)
    cur.execute("""UPDATE vaga SET status=?, modalidade_atual=?,
                   modalidade_ultima_matricula=?, candidato_atual_id=?, preenchida=?
                   WHERE id=?""",
                (conv["snap_vaga_status"] or "ABERTA",
                 conv["snap_vaga_mod_atual"] or conv["modalidade_convocacao"],
                 conv["snap_vaga_mod_ultima"],
                 cand_id,
                 1 if (conv["snap_vaga_status"] == "PREENCHIDA") else 0,
                 vaga_id))

    # 3) Limpar o resultado e os snapshots
    cur.execute("""UPDATE convocacao SET resultado=NULL, bloqueou_cotas=0,
                   snap_situacao=NULL, snap_vaga_status=NULL,
                   snap_vaga_mod_atual=NULL, snap_vaga_mod_ultima=NULL
                   WHERE id=?""", (convocacao_id,))

    # 4) Rastreabilidade: registra a correção (não apaga o histórico)
    _log(conn, proc, conv["chamada_id"], cand_id, vaga_id, conv["modalidade_convocacao"],
         "CORRECAO",
         f"Resultado '{resultado_errado}' desfeito por correção manual. "
         f"Estado revertido; convocação volta a AGUARDANDO.")

    conn.commit()
    conn.close()
    return {"ok": True, "resultado_desfeito": resultado_errado}


# ----------------------------------------------------------------------------- 
# ETAPA 4 — Vaga liberada após início das aulas (§37/§38)
# ----------------------------------------------------------------------------- 
def liberar_vaga_pos_aulas(vaga_id, motivo="Desistência após o início das aulas."):
    """Vaga preenchida volta ao fluxo porque o ocupante DESISTIU APÓS O INÍCIO das
    aulas. O candidato sai com o status próprio 'DESISTIU_APOS_INICIO' (distinto de
    'PERDEU_VAGA'/não compareceu, que é resultado de matrícula na chamada). A vaga
    reabre pela modalidade da ÚLTIMA matrícula (§38), não a original."""
    conn = get_conn()
    cur = conn.cursor()
    v = cur.execute("SELECT * FROM vaga WHERE id=?", (vaga_id,)).fetchone()
    proc = cur.execute("SELECT processo_id p FROM curso WHERE id=?", (v["curso_id"],)).fetchone()["p"]
    mod = v["modalidade_ultima_matricula"] or v["modalidade_atual"]

    if v["candidato_atual_id"]:
        cur.execute("UPDATE elegibilidade SET situacao_atual='DESISTIU_APOS_INICIO', matriculado=0 WHERE candidato_id=?",
                    (v["candidato_atual_id"],))
    cur.execute("""UPDATE vaga SET status='LIBERADA', preenchida=0,
                   candidato_atual_id=NULL, modalidade_atual=? WHERE id=?""", (mod, vaga_id))
    _log(conn, proc, None, v["candidato_atual_id"], vaga_id, mod, "VAGA_LIBERADA",
         f"{motivo} Reabre pela modalidade da última matrícula: {mod} (§38).")
    conn.commit()
    conn.close()


# ----------------------------------------------------------------------------- 
# CONSULTA: uma vaga livre ainda tem alguém elegível para chamar?
# ----------------------------------------------------------------------------- 
def vaga_tem_elegivel(conn, vaga):
    """Verifica, SEM gravar nada, se a vaga livre tem algum candidato elegível
    seguindo a cadeia de remanejamento a partir da modalidade atual dela.
    Retorna True se há quem chamar, False se a lista esgotou.

    É uma consulta pura (não registra log, não convoca), usada só para informar
    a situação na tela de Vagas. Reflete o estado ATUAL do processo."""
    ordem = get_ordem_vigente(conn)
    curso_id = vaga["curso_id"]
    mod_inicial = vaga["modalidade_atual"]
    cadeia = [mod_inicial] + _cadeia_remanejamento(ordem, mod_inicial)
    for mod in cadeia:
        cands = conn.execute(f"""
            SELECT c.*, e.* FROM candidato c
            JOIN elegibilidade e ON e.candidato_id=c.id
            WHERE c.curso_id=? AND c.pos_{mod.lower()} IS NOT NULL
            ORDER BY c.pos_{mod.lower()}""", (curso_id,)).fetchall()
        for c in cands:
            ok, _ = elegivel_para(c, c, mod)
            if ok:
                return True
    return False


# ----------------------------------------------------------------------------- 
# EXCLUSÃO DE CHAMADA — apaga a última chamada e reverte tudo que ela causou
# ----------------------------------------------------------------------------- 
def excluir_chamada(chamada_id):
    """Exclui uma chamada de matrícula inteira, revertendo todos os seus efeitos.

    Regras de segurança:
      - só a ÚLTIMA chamada de matrícula do processo pode ser excluída;
      - a 1ª chamada NÃO pode ser excluída (é a distribuição oficial da banca;
        para refazê-la, reimporte a planilha num processo novo).

    Reverte, para cada convocação da chamada (em ordem inversa à criação):
      - se teve resultado registrado, desfaz os efeitos usando o snapshot
        (matrícula, eliminação, bloqueio de cotas que ela causou, estado da vaga);
      - se ficou só convocada (sem resultado), reverte a marca de CONVOCADO e
        devolve a vaga ao estado aberto.
    Depois apaga as convocações, os logs e a própria chamada."""
    conn = get_conn()
    cur = conn.cursor()

    ch = cur.execute("SELECT * FROM chamada WHERE id=?", (chamada_id,)).fetchone()
    if not ch:
        conn.close(); raise ValueError("Chamada não encontrada.")
    if ch["tipo"] != "MATRICULA":
        conn.close(); raise ValueError("Só chamadas de matrícula podem ser excluídas.")

    proc = ch["processo_id"]

    # Chamada EM MONTAGEM (fluxo de consulta): descarta tudo e volta como se não
    # tivesse iniciado. Reverte cada convocação conforme seu estado atual:
    #   - EM_CONSULTA: só apaga (não mudou estado do candidato);
    #   - CONVOCADO_NR / NULL (interesse): candidato volta a AGUARDANDO, vaga reabre;
    #   - DESISTENTE: desfaz a desistência (volta AGUARDANDO, desbloqueia cotas).
    if ch["em_montagem"]:
        convs = cur.execute("SELECT * FROM convocacao WHERE chamada_id=?", (chamada_id,)).fetchall()
        for conv in convs:
            cand_id = conv["candidato_id"]; vaga_id = conv["vaga_id"]; res = conv["resultado"]
            if res == "DESISTENTE":
                cur.execute("""UPDATE elegibilidade SET situacao_atual='AGUARDANDO',
                               cotas_bloqueadas=0 WHERE candidato_id=?""", (cand_id,))
            elif res in (None, "CONVOCADO_NR"):
                cur.execute("UPDATE elegibilidade SET situacao_atual='AGUARDANDO' WHERE candidato_id=?",
                            (cand_id,))
                if vaga_id is not None:
                    cur.execute("UPDATE vaga SET candidato_atual_id=NULL WHERE id=? AND candidato_atual_id=?",
                                (vaga_id, cand_id))
            # EM_CONSULTA: nada a reverter no candidato
        cur.execute("DELETE FROM convocacao WHERE chamada_id=?", (chamada_id,))
        cur.execute("DELETE FROM log_decisao WHERE chamada_id=?", (chamada_id,))
        cur.execute("DELETE FROM chamada WHERE id=?", (chamada_id,))
        conn.commit(); conn.close()
        return {"ok": True, "numero_excluido": ch["numero"], "em_montagem": True}

    # a "última chamada" é por curso (numeração por curso)
    ultima = cur.execute("""SELECT MAX(numero) n FROM chamada
                            WHERE processo_id=? AND tipo='MATRICULA' AND curso_id IS ?""",
                         (proc, ch["curso_id"])).fetchone()["n"]
    if ch["numero"] != ultima:
        conn.close()
        raise ValueError(f"Só é possível excluir a última chamada ({ultima}ª). "
                         f"Esta é a {ch['numero']}ª.")
    if ch["numero"] == 1:
        conn.close()
        raise ValueError("A 1ª chamada não pode ser excluída (é a distribuição "
                         "oficial da banca). Para recomeçar, reimporte a planilha.")

    # convocações desta chamada, em ordem inversa à criação
    convs = cur.execute("""SELECT * FROM convocacao WHERE chamada_id=?
                           ORDER BY id DESC""", (chamada_id,)).fetchall()

    for conv in convs:
        cand_id = conv["candidato_id"]
        vaga_id = conv["vaga_id"]

        if conv["resultado"] is not None:
            # tinha resultado: reverte pelos snapshots (igual à correção).
            # Se o snapshot era CONVOCADO, foi esta chamada (que está sendo apagada)
            # que o convocou; então ele volta a AGUARDANDO, não a CONVOCADO.
            situacao_volta = conv["snap_situacao"] or "AGUARDANDO"
            if situacao_volta == "CONVOCADO":
                situacao_volta = "AGUARDANDO"
            cur.execute("""UPDATE elegibilidade
                           SET matriculado=0, modalidade_matricula=NULL,
                               situacao_atual=?
                           WHERE candidato_id=?""",
                        (situacao_volta, cand_id))
            if conv["bloqueou_cotas"]:
                cur.execute("UPDATE elegibilidade SET cotas_bloqueadas=0 WHERE candidato_id=?",
                            (cand_id,))
            if vaga_id is not None:
                cur.execute("""UPDATE vaga SET status=?, modalidade_atual=?,
                               modalidade_ultima_matricula=?, candidato_atual_id=?,
                               preenchida=? WHERE id=?""",
                            (conv["snap_vaga_status"] or "ABERTA",
                             conv["snap_vaga_mod_atual"] or conv["modalidade_convocacao"],
                             conv["snap_vaga_mod_ultima"],
                             None,
                             1 if (conv["snap_vaga_status"] == "PREENCHIDA") else 0,
                             vaga_id))
        else:
            # só convocada, sem resultado: candidato volta a aguardar; vaga reabre.
            cur.execute("""UPDATE elegibilidade SET situacao_atual='AGUARDANDO'
                           WHERE candidato_id=? AND situacao_atual='CONVOCADO'""",
                        (cand_id,))
            if vaga_id is not None:
                cur.execute("""UPDATE vaga SET candidato_atual_id=NULL, status='ABERTA'
                               WHERE id=? AND candidato_atual_id=?""", (vaga_id, cand_id))

    # apaga convocações, logs e a chamada
    cur.execute("DELETE FROM convocacao WHERE chamada_id=?", (chamada_id,))
    cur.execute("DELETE FROM log_decisao WHERE chamada_id=?", (chamada_id,))
    cur.execute("DELETE FROM chamada WHERE id=?", (chamada_id,))

    conn.commit()
    conn.close()
    return {"ok": True, "numero_excluido": ch["numero"]}


# ----------------------------------------------------------------------------- 
def _proximo_numero(conn, processo_id, tipo, curso_id=None):
    """Próximo número de chamada. Para MATRICULA, a numeração é POR CURSO
    (cada curso tem sua 1ª, 2ª, 3ª). Para HETERO, é por processo (a hetero é
    do processo inteiro)."""
    if tipo == "MATRICULA" and curso_id is not None:
        r = conn.execute("""SELECT COALESCE(MAX(numero),0)+1 n FROM chamada
                            WHERE processo_id=? AND tipo=? AND curso_id=?""",
                         (processo_id, tipo, curso_id)).fetchone()
    else:
        r = conn.execute("""SELECT COALESCE(MAX(numero),0)+1 n FROM chamada
                            WHERE processo_id=? AND tipo=? AND curso_id IS NULL""",
                         (processo_id, tipo)).fetchone()
    return r["n"]


# ----------------------------------------------------------------------------- 
# Estimativa de chance de convocação (apoio ao atendimento — uso interno)
# ----------------------------------------------------------------------------- 
def estimar_chance(candidato_id):
    """Estima, de forma HONESTA e baseada em dados reais, a perspectiva de um
    candidato ainda em espera ser convocado. Não inventa porcentagem: devolve uma
    FAIXA qualitativa (Boa/Média/Remota/…) com os números que a sustentam.

    Método (por modalidade em que o candidato figura e ainda disputa):
      - fila_frente: quantos à frente dele (posição menor) ainda estão ATIVOS
        (não matriculados/eliminados/desistentes) e poderiam ocupar vaga antes;
      - vagas desta modalidade e quantas já foram preenchidas (matrículas);
      - ritmo: média de vagas preenchidas por chamada já realizada.
    A melhor perspectiva entre as modalidades do candidato é a que vale.
    """
    conn = get_conn()
    cur = conn.cursor()
    cand = cur.execute("""SELECT c.*, e.* FROM candidato c
                          JOIN elegibilidade e ON e.candidato_id=c.id
                          WHERE c.id=?""", (candidato_id,)).fetchone()
    if not cand:
        conn.close(); return None
    curso_id = cand["curso_id"]
    processo_id = cur.execute("SELECT processo_id FROM curso WHERE id=?", (curso_id,)).fetchone()["processo_id"]
    sit = (cand["situacao_atual"] or "").upper()

    # casos terminais: não há o que estimar
    if cand["matriculado"] or sit == "MATRICULADO":
        conn.close(); return {"faixa": "Matriculado", "detalhe": "Candidato já matriculado.", "encerrado": True}
    if sit in ("ELIMINADO", "DESISTENTE", "PERDEU_VAGA", "INDEFERIDO", "DESISTIU_APOS_INICIO"):
        rotulo = {"ELIMINADO": "Eliminado", "DESISTENTE": "Desistente",
                  "PERDEU_VAGA": "Perdeu a vaga", "INDEFERIDO": "Indeferido",
                  "DESISTIU_APOS_INICIO": "Desistiu após início"}[sit]
        conn.close(); return {"faixa": "Fora da disputa", "detalhe": f"Situação: {rotulo}.", "encerrado": True}
    if sit == "CONVOCADO":
        conn.close(); return {"faixa": "Convocado", "detalhe": "Já convocado; aguardando a matrícula.", "encerrado": True}

    # número de chamadas de matrícula já realizadas (publicadas) neste curso
    n_chamadas = cur.execute("""SELECT COUNT(*) n FROM chamada
                               WHERE curso_id=? AND tipo='MATRICULA' AND em_montagem=0""",
                            (curso_id,)).fetchone()["n"]

    # Taxa de ROTATIVIDADE observada: entre os convocados que já tiveram um
    # resultado de matrícula, que fração NÃO matriculou (desistiu / não compareceu /
    # não realizou / indeferido). Essa fração estima quantas das vagas hoje ocupadas
    # por convocados ainda sem resultado tendem a reabrir, fazendo a fila andar.
    res = cur.execute("""SELECT
            SUM(CASE WHEN cv.resultado='HOMOLOGADO' THEN 1 ELSE 0 END) ok,
            SUM(CASE WHEN cv.resultado IN ('INDEFERIDO','NAO_COMPARECEU','NAO_REALIZOU','DESISTENTE') THEN 1 ELSE 0 END) saiu
          FROM convocacao cv JOIN chamada ch ON ch.id=cv.chamada_id
          WHERE ch.curso_id=? AND ch.tipo='MATRICULA'""", (curso_id,)).fetchone()
    ok = res["ok"] or 0; saiu = res["saiu"] or 0
    taxa_saida = (saiu / (ok + saiu)) if (ok + saiu) > 0 else 0.0

    # modalidades em que o candidato figura (tem posição na lista)
    mods = [m for m in MODALIDADES if cand[f"pos_{m.lower()}"] is not None]
    melhor = None
    for m in mods:
        # PPI exige homologação para contar nessa modalidade
        if m in MODALIDADES_PPI and (cand["resultado_hetero"] != "HOMOLOGADO"):
            continue
        if m != "AC" and cand["cotas_bloqueadas"]:
            continue
        pos = cand[f"pos_{m.lower()}"]
        # quantos à frente dele ainda estão ativos (poderiam ocupar vaga antes)
        frente = cur.execute(f"""SELECT COUNT(*) n FROM candidato c
            JOIN elegibilidade e ON e.candidato_id=c.id
            WHERE c.curso_id=? AND c.pos_{m.lower()} IS NOT NULL
              AND c.pos_{m.lower()} < ?
              AND UPPER(e.situacao_atual) NOT IN ('MATRICULADO','ELIMINADO','DESISTENTE','PERDEU_VAGA','INDEFERIDO','DESISTIU_APOS_INICIO')
              AND e.matriculado=0""", (curso_id, pos)).fetchone()["n"]
        # vagas desta modalidade: total, livres agora, e ocupadas por quem ainda
        # não tem resultado (podem reabrir pela rotatividade).
        total_vagas = cur.execute("SELECT COUNT(*) n FROM vaga WHERE curso_id=? AND modalidade_original=?",
                                  (curso_id, m)).fetchone()["n"]
        vagas_livres = cur.execute("""SELECT COUNT(*) n FROM vaga
            WHERE curso_id=? AND modalidade_original=? AND status IN ('ABERTA','LIBERADA')
              AND candidato_atual_id IS NULL""", (curso_id, m)).fetchone()["n"]
        # vagas ocupadas por convocados ainda SEM resultado (pendentes de matrícula)
        pendentes = cur.execute("""SELECT COUNT(*) n FROM convocacao cv
            JOIN chamada ch ON ch.id=cv.chamada_id
            JOIN vaga v ON v.id=cv.vaga_id
            WHERE ch.curso_id=? AND v.modalidade_original=?
              AND cv.resultado IS NULL AND cv.candidato_id IS NOT NULL""",
            (curso_id, m)).fetchone()["n"]
        # vagas hoje OCUPADAS por quem já matriculou nesta modalidade: uma fração
        # delas tende a reabrir no futuro (desistência/não-comparecimento pós-aulas),
        # segundo a taxa observada. É o que faz a fila andar mesmo com tudo cheio.
        ocupadas = cur.execute("""SELECT COUNT(*) n FROM vaga
            WHERE curso_id=? AND modalidade_original=? AND status='PREENCHIDA'
              AND candidato_atual_id IS NOT NULL""", (curso_id, m)).fetchone()["n"]
        # vagas que devem abrir à frente:
        #   livres agora + fração dos pendentes que sai + projeção de saídas futuras
        #   entre os já ocupantes (rotatividade histórica aplicada ao futuro).
        vagas_a_abrir = (vagas_livres
                         + round(pendentes * taxa_saida)
                         + round(ocupadas * taxa_saida))
        cand_m = {"modalidade": m, "posicao": pos, "frente": frente,
                  "vagas": total_vagas, "vagas_livres": vagas_livres,
                  "vagas_a_abrir": vagas_a_abrir}
        # escolhe a modalidade com MENOS gente à frente (melhor perspectiva)
        if melhor is None or frente < melhor["frente"]:
            melhor = cand_m

    if not melhor:
        conn.close()
        return {"faixa": "Remota", "detalhe": "Não figura em nenhuma lista elegvel no momento.",
                "encerrado": False}

    conn.close()
    frente = melhor["frente"]
    abrir = melhor["vagas_a_abrir"]
    # A faixa compara quem está à frente com as vagas que devem abrir à frente:
    #   vaga livre agora e ninguém na frente -> Iminente
    #   dá para alcançar com as vagas previstas -> Boa
    #   fica perto (até ~2x) -> Média
    #   bem além do que deve abrir -> Remota
    if melhor["vagas_livres"] > 0 and frente == 0:
        faixa = "Iminente"
    elif frente <= abrir:
        faixa = "Boa"
    elif frente <= abrir * 2 + 1:
        faixa = "Média"
    else:
        faixa = "Remota"

    m = melhor["modalidade"]
    det = (f"Melhor fila: {m} (posição {melhor['posicao']}). "
           f"{frente} candidato(s) à frente ainda na disputa; "
           f"≈ {abrir} vaga(s) tendem a abrir (vagas livres + projeção pela "
           f"rotatividade de {round(taxa_saida*100)}% observada no processo). "
           f"{n_chamadas} chamada(s) já realizada(s).")
    return {"faixa": faixa, "detalhe": det, "encerrado": False,
            "frente": frente, "modalidade": m, "posicao": melhor["posicao"],
            "vagas_a_abrir": abrir}
