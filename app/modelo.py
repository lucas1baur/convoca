"""
Gera a planilha-modelo de importação, em memória (bytes), para download.

Mantê-la gerada por código (em vez de um .xlsx fixo na pasta) garante que o
modelo esteja SEMPRE alinhado às modalidades reconhecidas pelo sistema
(db.MODALIDADES) e ao cabeçalho que o importador espera (importador.COLMAP).
Se um dia as modalidades mudarem, o modelo acompanha automaticamente.
"""

import io
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from .db import MODALIDADES

# Cabeçalho fixo, na ordem, exatamente com os nomes que o importador procura.
# EMAIL e TELEFONE são opcionais (dados de contato): podem ficar em branco e não
# interferem em nada na classificação/convocação — servem só para o contato.
COLS_FIXAS = [
    "POSIÇÃO", "INSCRIÇÃO", "CPF", "NOME", "VAGA",
    "MODALIDADE INSCRIÇÃO", "NOTA", "SITUAÇÃO", "MODALIDADE CLASSIFICAÇÃO",
    "EMAIL", "TELEFONE",
]


def gerar_modelo_bytes():
    """Devolve os bytes de um .xlsx modelo pronto para preencher."""
    header = COLS_FIXAS + MODALIDADES

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Classificacao"

    # Linha 1: aviso (o importador acha o cabeçalho pela linha que tem POSIÇÃO/INSCRIÇÃO,
    # então um título acima não atrapalha).
    ws.cell(1, 1, "MODELO DE IMPORTAÇÃO — CONVOCA  |  Preencha a partir da linha 3. "
                  "NÃO altere os nomes das colunas (linha 2).")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(header))
    ws.cell(1, 1).font = Font(bold=True, size=11, color="8B0000")
    ws.cell(1, 1).alignment = Alignment(horizontal="left")

    # Linha 2: cabeçalho real.
    azul = PatternFill("solid", fgColor="1F3B5B")
    branco = Font(bold=True, color="FFFFFF", size=10)
    borda = Border(*[Side(style="thin", color="B0B0B0")] * 4)
    for j, nome in enumerate(header, start=1):
        cc = ws.cell(2, j, nome)
        cc.fill = azul
        cc.font = branco
        cc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cc.border = borda

    # Linha 3: exemplo em cinza-itálico, para orientar o preenchimento.
    exemplo = [1, "12345", "***.***.***-**", "FULANO DE TAL (exemplo)", "Nome do Curso",
               "LB_PPI", 85.5, "CLASSIFICADO", "LB_PPI",
               "fulano@email.com", "(33) 99999-0000"] + ["" for _ in MODALIDADES]
    idx_lbppi = len(COLS_FIXAS) + MODALIDADES.index("LB_PPI")
    exemplo[idx_lbppi] = 1  # posição de exemplo na coluna LB_PPI
    for j, val in enumerate(exemplo, start=1):
        cc = ws.cell(3, j, val)
        cc.font = Font(italic=True, color="888888", size=9)

    larguras = [9, 11, 16, 32, 22, 16, 7, 14, 18, 26, 18] + [8] * len(MODALIDADES)
    for j, w in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "A3"

    # Aba de instruções.
    ws2 = wb.create_sheet("Instruções")
    instr = [
        ("Como preencher o modelo do Convoca", True),
        ("", False),
        ("1. Preencha os dados a partir da linha 3 da aba 'Classificacao'. "
         "NÃO altere os nomes das colunas (linha 2).", False),
        ("2. Uma linha por candidato. A INSCRIÇÃO é a chave única (não repita).", False),
        ("3. SITUAÇÃO deve ser 'CLASSIFICADO' ou 'LISTA DE ESPERA'.", False),
        ("4. VAGA = nome do curso. Todos os candidatos de um mesmo arquivo devem ter "
         "o mesmo nome de curso.", False),
        ("5. MODALIDADE CLASSIFICAÇÃO = a modalidade em que a banca classificou o "
         "candidato (ex.: AC, LB_PPI, LI_EP...). Deixe em branco para quem está em "
         "lista de espera sem classificação.", False),
        ("6. Colunas de modalidade (AC ... V_PcD): coloque a POSIÇÃO do candidato "
         "naquela lista. Deixe em branco se ele não figura na lista.", False),
        ("7. EMAIL e TELEFONE são opcionais: servem apenas para facilitar o contato "
         "com o candidato na hora da chamada. Podem ficar em branco.", False),
        ("8. O sistema não recalcula nada: apenas transcreve a classificação oficial "
         "da banca.", False),
        ("", False),
        ("Modalidades reconhecidas:", True),
        (", ".join(MODALIDADES), False),
    ]
    for i, (txt, bold) in enumerate(instr, start=1):
        cc = ws2.cell(i, 1, txt)
        if bold:
            cc.font = Font(bold=True, size=12, color="1F3B5B")
    ws2.column_dimensions["A"].width = 120

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()
