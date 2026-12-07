# -*- coding: utf-8 -*-
"""Vigia do Alerta. O Windows roda este programa a cada 5 minutos (agendador de tarefas), mesmo com o Alerta fechado.
- No comeco de cada turno deste computador: se o Alerta nao esta aberto, abre sozinho.
- Passados alguns minutos do comeco: se ninguem ligou o Alerta (nao escolheu o nome), avisa a Ana no bot privado.
Horarios ficam em horarios.json (atualizado sozinho pelo GitHub). Este computador e identificado por computador.txt."""
import json, os, socket, subprocess, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta

PASTA = os.path.dirname(os.path.abspath(__file__))
TESTE = os.environ.get("VIGIA_TESTE") == "1"          # modo teste: nao abre nada e nao envia nada, so mostra


def agora():
    v = os.environ.get("VIGIA_AGORA")                    # so pra teste: "2026-12-07 07:20"
    return datetime.strptime(v, "%Y-%m-%d %H:%M") if v else datetime.now()


def ler_json(nome, padrao):
    try:
        with open(os.path.join(PASTA, nome), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return padrao


def alerta_aberto(porta):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", porta)) == 0       # o Alerta segura essa porta enquanto esta aberto
    finally:
        s.close()


def avisar_ana(txt):
    print("AVISO:", txt)
    if TESTE:
        return
    try:
        c = ler_json("bot_resumo.json", {})
        tok, chats = c.get("token", ""), c.get("chats", [])
        for chat in chats:
            dados = urllib.parse.urlencode({"chat_id": chat, "text": txt}).encode()
            urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % tok, dados, timeout=20).read()
    except Exception as e:
        print("nao consegui avisar:", e)


def abrir_alertas():
    print("ABRINDO o Alerta")
    if TESTE:
        return
    bat = os.path.join(PASTA, "Abrir_Alertas.bat")
    subprocess.Popen(["cmd", "/c", "start", "", "/min", bat], cwd=PASTA)


def main():
    try:
        meu = open(os.path.join(PASTA, "computador.txt"), encoding="utf-8").read().strip().lower()
    except Exception:
        return
    h = ler_json("horarios.json", {})
    espera = int(h.get("avisar_apos_min", 15))
    janela = int(h.get("janela_min", 120))
    estado_arq = os.path.join(PASTA, "vigia_estado.json")
    estado = ler_json("vigia_estado.json", {})
    t = agora()
    mudou = False
    for turno in h.get("turnos", []):
        if turno.get("computador", "").lower() != meu:
            continue
        hh, mm = [int(x) for x in turno["inicio"].split(":")]
        # considera o inicio de hoje e o de ontem (turno que comeca perto da meia-noite)
        for dia in (t.date(), t.date() - timedelta(days=1)):
            ini = datetime(dia.year, dia.month, dia.day, hh, mm)
            dec = (t - ini).total_seconds() / 60.0
            if not (0 <= dec < janela):
                continue
            chave = "%s %s" % (dia.isoformat(), turno["inicio"])
            e = estado.setdefault(chave, {})
            ligou = os.path.exists(os.path.join(PASTA, "turno_aberto.json")) or \
                os.path.exists(os.path.join(PASTA, "turno_aberto_vanessinha.json"))
            aberto = alerta_aberto(47810) or alerta_aberto(47811)
            if not aberto and not e.get("abriu"):
                abrir_alertas()
                e["abriu"] = True
                mudou = True
            if dec >= espera and not ligou and not e.get("avisou"):
                if aberto:
                    motivo = "o Alerta esta aberto, mas ninguem escolheu o nome"
                else:
                    motivo = "o Alerta estava fechado (tentei abrir sozinho)"
                avisar_ana("⚠️ Ninguem ligou o Alerta no turno de %s das %s (ja sao %s): %s."
                           % (turno.get("quem", "?"), turno["inicio"], t.strftime("%H:%M"), motivo))
                e["avisou"] = True
                mudou = True
    # limpa o estado de dias antigos
    limite = (t.date() - timedelta(days=3)).isoformat()
    for k in [k for k in estado if k[:10] < limite]:
        estado.pop(k)
        mudou = True
    if mudou and not TESTE:
        with open(estado_arq, "w", encoding="utf-8") as f:
            json.dump(estado, f)


if __name__ == "__main__":
    main()
