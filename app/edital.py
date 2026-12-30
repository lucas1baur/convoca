"""
Geração da LEGENDA (notas de origem da vaga) para o edital de convocação,
no padrão do modelo oficial do IFNMG Campus Teófilo Otoni.

Cada candidato convocado que NÃO é o classificado direto da banca naquela vaga
(ou seja, ocupa vaga aberta por remanejamento, desistência, não homologação na
banca ou reabertura §37) recebe uma marca numérica (1), (2)... ao lado do nome,
e no rodapé da tabela do edital aparece a nota explicando a origem da vaga.

A reconstrução é feita lendo a TRILHA DE LOGS da vaga (log_decisao por vaga_id),
que o motor já grava a cada decisão (§41). Nada é inventado: cada frase sai dos
fatos registrados. Para origens que não têm uma das 5 frases do modelo (ex.:
reabertura §37), monta-se um texto genérico fiel ao que o sistema registrou.

Uso: notas_por_chamada(conn, chamada_id) -> dict {convocacao_id: {"marca": int|None,
"nota": str|None}} e a lista ordenada de notas para o rodapé.
"""

from .db import MODALIDADES_PPI, MODALIDADES_Q

# Edital nº de referência da classificação da banca e da heteroidentificação.
# Ficam como marcadores que o usuário troca pelos números reais do processo.
_EDITAL_REFS = "Edital de classificação; Edital de heteroidentificação"


def _primeiro_nome_sobrenome(nome):
    return (nome or "").strip()


def modalidade_edital(m):
    """Mantém a sigla como no sistema (AC, LB_PPI, LI_EP...). O modelo do edital
    usa exatamente essas siglas na coluna 'Modalidade de convocação'."""
    return m or ""


def _logs_da_vaga(conn, vaga_id):
    return conn.execute(
        """SELECT l.acao, l.modalidade, l.motivo, l.candidato_id, l.id,
                  c.nome cand_nome
           FROM log_decisao l
           LEFT JOIN candidato c ON c.id=l.candidato_id
           WHERE l.vaga_id=? ORDER BY l.id""", (vaga_id,)).fetchall()


def _resultado_hetero(conn, candidato_id):
    if candidato_id is None:
        return None
    r = conn.execute("SELECT resultado_hetero FROM elegibilidade WHERE candidato_id=?",
                     (candidato_id,)).fetchone()
    return (r["resultado_hetero"] if r else None)


def _quem_desistiu_da_vaga(conn, vaga_id):
    """Nome do candidato cuja desistência abriu esta vaga para o próximo da lista.
    Pega o ÚLTIMO log DESISTENTE da vaga que NO FIM continuou valendo (ou seja, que
    não foi revertido por uma CORRECAO posterior do mesmo candidato). Se a desistência
    foi desfeita, aquele candidato não desistiu de fato, então não entra na frase.
    Devolve o nome, ou None se não houver desistência válida registrada."""
    logs = conn.execute(
        """SELECT l.acao, l.candidato_id, l.motivo, c.nome
           FROM log_decisao l JOIN candidato c ON c.id=l.candidato_id
           WHERE l.vaga_id=? AND l.candidato_id IS NOT NULL
             AND l.acao IN ('DESISTENTE','CORRECAO')
           ORDER BY l.id""", (vaga_id,)).fetchall()
    # estado da desistência por candidato: True = desistiu e continua valendo
    desistiu = {}
    nome = {}
    for l in logs:
        nome[l["candidato_id"]] = l["nome"]
        if l["acao"] == "DESISTENTE":
            desistiu[l["candidato_id"]] = True
        elif l["acao"] == "CORRECAO" and "DESISTENTE' desfeito" in (l["motivo"] or ""):
            desistiu[l["candidato_id"]] = False
    # pega o último (na ordem dos logs) que ainda consta como desistente
    ultimo = None
    for l in logs:
        if l["acao"] == "DESISTENTE" and desistiu.get(l["candidato_id"]):
            ultimo = l["nome"]
    return ultimo


def _titular_banca_da_vaga(conn, vaga_id):
    """Quem a banca classificou originalmente nesta vaga. A vaga foi derivada de
    um classificado (derivar_vagas), mas candidato_atual_id muda ao longo do
    processo. O titular original é o primeiro candidato que aparece nos logs da
    vaga ligado à modalidade_original — tipicamente num PULADO 'Titular PPI...'
    ou no 1º CONVOCADO da 1ª chamada. Como fallback, devolve None."""
    row = conn.execute(
        """SELECT l.candidato_id, c.nome
           FROM log_decisao l JOIN candidato c ON c.id=l.candidato_id
           WHERE l.vaga_id=? AND l.candidato_id IS NOT NULL
             AND (l.motivo LIKE 'Titular%' OR l.acao='CONVOCADO')
           ORDER BY l.id LIMIT 1""", (vaga_id,)).fetchone()
    return (row["candidato_id"], row["nome"]) if row else (None, None)


def _nota_para_convocacao(conn, cv, vaga):
    """Monta a nota de origem de UMA convocação (ou None se for vaga direta).

    cv: row de convocacao (precisa de candidato_id, vaga_id, modalidade_convocacao,
        e o nome do ocupante em cv['nome']).
    vaga: row de vaga (modalidade_original, modalidade_atual).
    """
    ocupante = cv["nome"]
    mod_conv = cv["modalidade_convocacao"]
    mod_orig = vaga["modalidade_original"] if vaga else None
    vaga_id = cv["vaga_id"]
    if vaga_id is None or mod_conv is None:
        return None

    logs = _logs_da_vaga(conn, vaga_id)

    # ---- é vaga DIRETA? (classificado da banca, 1ª chamada, na própria modalidade)
    # Caracteriza-se por: existe um CONVOCADO deste ocupante cujo motivo começa
    # com '1ª chamada: classificado pela banca'.
    for l in logs:
        if (l["acao"] == "CONVOCADO" and l["candidato_id"] == cv["candidato_id"]
                and (l["motivo"] or "").startswith("1ª chamada: classificado pela banca")):
            return None  # vaga direta -> sem nota

    # ---- vaga NÃO-direta: descobrir a ORIGEM --------------------------------
    # titular original da vaga (quem a banca pôs ali)
    tit_id, tit_nome = _titular_banca_da_vaga(conn, vaga_id)
    reman = any(l["acao"] == "REMANEJADA" for l in logs)
    liberada = any(l["acao"] == "VAGA_LIBERADA" for l in logs)

    # (A) vaga aberta por NÃO HOMOLOGAÇÃO do titular PPI na banca -------------
    #     distingue AUSENTE (não compareceu) de INDEFERIDO (autodeclaração não
    #     confirmada) pelo resultado_hetero do titular.
    titular_ppi_nao_homologado = any(
        (l["motivo"] or "").startswith("Titular PPI classificado") for l in logs)

    if titular_ppi_nao_homologado and tit_nome:
        rh = _resultado_hetero(conn, tit_id)
        if rh == "AUSENTE":
            causa = "que não compareceu à banca de heteroidentificação"
        elif rh == "INDEFERIDO":
            causa = "que não teve a autodeclaração confirmada pela banca de heteroidentificação"
        else:
            causa = "não homologado(a) na banca de heteroidentificação"
        if mod_conv == mod_orig:
            # mesma modalidade: ocupada pelo próximo da lista da própria cota
            return (f"Vaga {mod_orig} de {tit_nome}, {causa}, ocupada por {ocupante}, "
                    f"o(a) próximo(a) da lista de espera {mod_orig}.")
        else:
            # remanejada para outra cota
            return (f"Vaga {mod_orig} de {tit_nome}, {causa}, remanejada para a "
                    f"modalidade {mod_conv}, ocupada por {ocupante}.")

    # (B) vaga reaberta por NÃO COMPARECIMENTO após matrícula (§37) -----------
    if liberada:
        # nome de quem liberou (último VAGA_LIBERADA)
        quem = None
        for l in logs:
            if l["acao"] == "VAGA_LIBERADA" and l["cand_nome"]:
                quem = l["cand_nome"]
        base = (f"Vaga reaberta por não comparecimento de {quem} após o início das aulas"
                if quem else "Vaga reaberta por não comparecimento do(a) matriculado(a) após o início das aulas")
        if mod_conv == mod_orig:
            return f"{base}, ocupada por {ocupante}, o(a) próximo(a) da lista de espera {mod_conv}."
        return f"{base}, remanejada para a modalidade {mod_conv}, ocupada por {ocupante}."

    # (C) remanejamento por FALTA DE LISTA na origem --------------------------
    if reman and mod_conv != mod_orig:
        return (f"Vaga {mod_orig} remanejada para a modalidade {mod_conv}, "
                f"porque não há candidatos(as) na lista de espera de {mod_orig}, "
                f"ocupada por {ocupante}.")

    # (D) desistência na MESMA modalidade (próximo da lista) ------------------
    #     Ex.: AC que desistiu -> próximo AC da lista de espera. Só gera nota se
    #     houver um desistente formal NOMEADO e VÁLIDO (desistência não revertida).
    #     Se a desistência foi desfeita por correção, a vaga NÃO é 'decorrente de
    #     desistência': retorna None (sem marca, tratada como vaga normal).
    if mod_conv == mod_orig:
        desistente = _quem_desistiu_da_vaga(conn, vaga_id)
        if desistente:
            return (f"Vaga {mod_orig} decorrente de desistência formal de {desistente}, "
                    f"ocupada por {ocupante}, o(a) próximo(a) da lista de espera {mod_orig}.")
        return None

    # (E) fallback genérico fiel ---------------------------------------------
    #     Mudou de modalidade mas nenhum dos casos acima bateu. Se houver
    #     desistência formal válida registrada, nomeia; senão, descreve o
    #     remanejamento sem afirmar desistência.
    desistente = _quem_desistiu_da_vaga(conn, vaga_id)
    if desistente:
        return (f"Vaga {mod_orig} de {desistente}, que desistiu, remanejada para "
                f"{mod_conv}, ocupada por {ocupante}.")
    return (f"Vaga {mod_orig} remanejada para {mod_conv}, ocupada por {ocupante}.")


def notas_por_chamada(conn, chamada_id):
    """Para uma chamada de matrícula, devolve um mapa {convocacao_id: nota_str}
    com UMA entrada por convocação que ocupa vaga não-direta (as que recebem marca
    no edital). A NUMERAÇÃO (1),(2)... é feita no front, na ordem em que ele renderiza
    as linhas (ordem de classificação da chamada = ordem do edital), para que a marca
    ao lado do nome bata exatamente com o número da nota no rodapé.
    """
    convs = conn.execute(
        """SELECT cv.id, cv.candidato_id, cv.vaga_id, cv.modalidade_convocacao,
                  cv.resultado, c.nome,
                  v.modalidade_original, v.modalidade_atual
           FROM convocacao cv
           JOIN candidato c ON c.id=cv.candidato_id
           LEFT JOIN vaga v ON v.id=cv.vaga_id
           WHERE cv.chamada_id=?
           ORDER BY cv.id""", (chamada_id,)).fetchall()
    notas = {}
    for cv in convs:
        if cv["resultado"] == "DESISTENTE":
            continue
        vaga = {"modalidade_original": cv["modalidade_original"],
                "modalidade_atual": cv["modalidade_atual"]} if cv["vaga_id"] else None
        nota = _nota_para_convocacao(conn, cv, vaga)
        if nota:
            notas[cv["id"]] = nota
    return notas
