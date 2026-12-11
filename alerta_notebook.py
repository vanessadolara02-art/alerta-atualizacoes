# -*- coding: utf-8 -*-
"""
Alerta da dini (notebook) - com painel de botoes.
- Te chamam no PV  -> toca o alerta que vai subindo (dins -> apito/buzina -> sirene).
- Te marcam (@) num grupo -> toca os 3 bips (uma vez).
- Para quando voce responde ou abre a conversa; se nao parar, repete.
- Painel: ligar/desligar tudo, so PV, so grupos, parar o som, e IGNORAR quem nao precisa apitar.
Nao responde nem manda nada: so le e toca som.
"""
import asyncio
from datetime import datetime, timedelta
import glob
import json
import os
import random
import re
import sys
import threading
import time
import tkinter as tk
import wave
import winsound

from telethon import TelegramClient, events

PASTA = os.path.dirname(os.path.abspath(__file__))
# Um programa, uma janela por conta:  py alerta_notebook.py            -> Aninha
#                                     py alerta_notebook.py Vanessinha -> Vanessinha
CONTA = (sys.argv[1] if len(sys.argv) > 1 else "Aninha").strip().capitalize()
_k = CONTA.lower()
SUF = "" if _k == "aninha" else "_" + _k
ARQ_CFG = os.path.join(PASTA, "config_alerta%s.json" % SUF)
ARQ_CONT = os.path.join(PASTA, "contadores%s.json" % SUF)
SESSAO = os.path.join(PASTA, "sessao_alerta%s" % SUF)


def som(*nomes):
    """Primeiro arquivo da pasta sons que existir ('' se nenhum)."""
    for n in nomes:
        p = os.path.join(PASTA, "sons", n)
        if os.path.exists(p):
            return p
    return ""


SOM_PV = os.path.join(PASTA, "sons", "pv.wav")
SOM_GRUPO = os.path.join(PASTA, "sons", "grupo.wav")
SOM_PEDIDO = som("pedido_%s.wav" % _k)              # so existe se foi gravado pra essa conta
SOM_PV_UMA_VEZ = som("pv_%s.wav" % _k)
SOM_POSTAGENS = som("postagens_%s.wav" % _k)
SOM_INTERAGIR = som("interagir_%s.wav" % _k)         # "atencao, na tela <nome>, 10 min sem pv, bora interagir?"
SOM_INTERAGIR_VAMOS = som("interagir_vamos.wav")     # "vou abrir 3 grupos..."
SOM_RESPOSTA = som("resposta_grupo_%s.wav" % _k)     # "te responderam no grupo <nome>, olha a sugestao"
SOM_PLIM = som("plim.wav")

# --- avisos de "bora interagir": 1o aviso com audio; se continuar parada, so plim + faixa vermelha
SUG_RESP = ["oii, td bem?", "kkk verdade, e vc?", "aah que bom, e vc como ta?",
            "obg, e vc?", "nossa mt bom, conta mais", "eu tb, bora conversar", "kkkk sim, e vc?"]
SUGESTOES = [
    "Que tal responder quem te chamou hoje?",
    "Que tal puxar um assunto novo num grupo?",
    "Que tal abrir 3 grupos e responder?",
]
inter = {"seq": 0, "vamos": False, "texto": "", "msg": None, "novo": False}
ped = {"msg": None, "texto": "", "novo": False}
cartoes_novos = []    # cartoes do robo (assunto/resposta pronta pra um grupo) que o painel vai mostrar na tela


def e_cartao(txt):
    return ("\u270d" in txt and "\u2514" in txt)

interagir_ult = 0.0

# --- contadores (so numeros, sem nome de grupo nem de pessoa)
cont = {"conversas": 0, "on": 0, "demorou": 0}
PARADO_LIM = 600          # 10 min sem mandar nada = parada
parado = {"noite": "", "seg": 0, "ult": 0.0}
conv_vistas = set()
ult_pedido = {}      # chat_id -> quando contei o ultimo "alguem disponivel" naquele grupo
_PEDIDO_RE = re.compile(r"\b(?:alguem|alguma|algum|tem\s+alguem)\s+(?:ai\s+)?(?:disponivel|on|online|chamada|video|call)\b")


def e_pedido_disponivel(texto):
    """'alguem disponivel / on / chamada' (as mesmas 3 frases do robo dos grupos)."""
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", (texto or "").lower()) if unicodedata.category(c) != "Mn")
    t = re.sub(r"\s+", " ", re.sub(r"[^\w@\s?]", " ", t)).strip()
    if not t or len(t) > 70 or t.count("@") >= 2 or "t me" in t or "http" in t:      # propaganda nao conta
        return False
    return bool(_PEDIDO_RE.search(t))


ON_RE = re.compile(r"^\s*(?:oi\s+)?(?:on|dispon[i\u00ed]vel|disp)(?:\s|$|[!.,?])|\b(?:to|t\u00f4|estou)\s+(?:on|dispon[i\u00ed]vel)\b")
ult_resp = {}          # chat_id -> quando voce respondeu por ultimo (conversa ativa)
pv_info = {}          # chat_id -> {"nome","user"}: pra abrir a conversa certa
gpend = {}            # chat_id -> {"nome", "t"}: grupos onde te responderam/marcaram e voce ainda nao falou
meu_id = [None]


def som_ou(arq, plano_b):
    return arq if arq and os.path.exists(arq) else plano_b


def carregar_cont():
    try:
        with open(ARQ_CONT, encoding="utf-8") as f:
            d = json.load(f)
        cont["conversas"] = int(d.get("conversas", 0))
        cont["on"] = int(d.get("on", 0))
        cont["demorou"] = int(d.get("demorou", 0))
        parado["noite"] = d.get("noite", "")
        parado["seg"] = int(d.get("parado", 0))
        conv_vistas.update(d.get("vistas", []))
    except Exception:
        pass


def salvar_hist():
    """Historico por noite (tempo parado em minutos), so num arquivo na pasta do alerta."""
    try:
        arq = ARQ_CONT.replace("contadores", "parado_historico")
        try:
            with open(arq, encoding="utf-8") as f:
                h = json.load(f)
        except Exception:
            h = {}
        h[parado["noite"]] = {"parado_min": parado["seg"] // 60}
        with open(arq, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(h.items())[-60:]), f, indent=1)
    except Exception:
        pass


def salvar_cont():
    try:
        with open(ARQ_CONT, "w", encoding="utf-8") as f:
            json.dump({"conversas": cont["conversas"], "on": cont["on"], "demorou": cont["demorou"],
                       "noite": parado["noite"], "parado": parado["seg"],
                       "vistas": sorted(conv_vistas)[-500:]}, f)
    except Exception:
        pass


def zerar():
    cont["conversas"] = 0
    cont["on"] = 0
    cont["demorou"] = 0
    parado["seg"], parado["ult"] = 0, time.time()
    conv_vistas.clear()
    salvar_cont()
    log("ZERADO (interacao, disponivel e atendimento demorado)")
    tocar(som_ou(SOM_PLIM, SOM_GRUPO))


def inter_atividade():
    """A pessoa mexeu nos grupos: o lembrete de 'parada' recomeca do zero."""
    inter["seq"] = 0
    inter["vamos"] = False
    inter["texto"] = ""


POST_INTERVALO = 80 * 60      # 1h20
POST_REPETIR = 5 * 60         # se ninguem tocar no FIZ, repete a cada 5 min
post_prox = 0.0
post_pend = False
post_ult = 0.0
ult_toque = 0.0
ARQ_LOG = os.path.join(PASTA, "alerta_log%s.txt" % SUF)
TRAVA = threading.Lock()

PADRAO = {
    "api_id": "",
    "api_hash": "",
    "repetir_segundos": 120,
    "duracao_pv": 23,
    "ignorar": [],          # ids ou @usuarios (PV) e "g:ID" (grupos)
    "ignorar_nomes": {},    # nome bonito de cada ignorado, pro painel
    "ligado": True,
    "avisar_pv": True,
    "avisar_grupos": True,
    "som_suave": False,                 # True = avisos de voz suaves (suave_1/2/3.wav), sem sino/sirene
    "suave_espera_segundos": 60,     # suave: 1 aviso por minuto (1o, 2o, 3o com sirene)
    "lembrar_apos_ler_segundos": 300,   # abriu a conversa e nao respondeu: apita de novo
}


ARQ_EV = os.path.join(PASTA, "eventos%s.log" % SUF)


def ev_log(tipo):
    """Diario do trabalho (so numeros, sem texto de conversa): 'segundos tipo'. O Relatorio.bat le isso."""
    try:
        with open(ARQ_EV, "a", encoding="utf-8") as f:
            f.write("%d %s\n" % (time.time(), tipo))
    except Exception:
        pass


def log(t):
    try:
        with open(ARQ_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%d/%m %H:%M:%S ") + str(t) + "\n")
    except Exception:
        pass
    print(time.strftime("%H:%M:%S ") + str(t))


def carregar():
    cfg = json.loads(json.dumps(PADRAO))
    try:
        with open(ARQ_CFG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        if SUF:     # conta nova: usa o mesmo api_id/api_hash ja configurado na Aninha
            try:
                with open(os.path.join(PASTA, "config_alerta.json"), encoding="utf-8") as f:
                    base = json.load(f)
                cfg["api_id"] = base.get("api_id", "")
                cfg["api_hash"] = base.get("api_hash", "")
            except Exception:
                pass
    return cfg


def salvar():
    with TRAVA:
        with open(ARQ_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)


cfg = carregar()
if not str(cfg["api_id"]).strip() or not str(cfg["api_hash"]).strip():
    print("Primeira vez! Pega no site my.telegram.org -> API development tools.")
    print("(Nao mande esses numeros pra ninguem nem escreva em chat.)")
    cfg["api_id"] = input("api_id: ").strip()
    cfg["api_hash"] = input("api_hash: ").strip()
    salvar()

pv_chegou = {}        # chat_id -> hora da 1a mensagem do cliente que ainda nao foi respondida
pv_de_novo = []       # clientes que chamaram de novo (o painel mostra o quadro com a opcao de nao avisar mais)
avisou_de_novo = set()
pausa = {"ativa": False, "ini": 0.0, "motivo": ""}   # pausa: a pessoa avisa que saiu (e porque)
quem = [""]                # quem esta trabalhando neste turno (pergunta ao abrir/ligar)
turno_ini = [time.time()]   # quando o turno comecou (abriu o Alerta ou apertou LIGAR)
LIMITE_DEMORA = 600   # cliente respondido depois de 10 min ou mais = atendimento demorado
pendentes = {}        # chat_id -> hora em que chamou
lidos = {}            # chat_id -> hora em que voce abriu (mas ainda nao respondeu)
recentes = []         # quem te chamou/marcou: dicts {chave, nome, tipo, hora}
tocando_ate = 0.0
ultimo_pv = 0.0
tentativa_pv = 0
ultimo_grupo = 0.0
cliente = None
repetiu = set()          # chats de PV que ja tocaram a 2a vez (so repete 1 vez)
PV_REPETE_SEG = 180
loop_tg = [None]


# ---------------- som ----------------
def _dur(arq):
    try:
        with wave.open(arq) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return cfg["duracao_pv"]


def escolher_pv(tentativa=0):
    """1o aviso: sorteia fala/engracado (sons/pv_voz*.wav). Se nao respondeu: so o brabo (sinos + sirene).
    Modo SUAVE: aviso 1 -> aviso 2 -> aviso 3 (1 por minuto; o 3o ja tem a sirene) e depois repete o 3o."""
    if cfg.get("som_suave"):
        arq = os.path.join(PASTA, "sons", "suave_%d.wav" % min(tentativa + 1, 3))
        if os.path.exists(arq):
            return arq, _dur(arq)
    if tentativa >= 1:
        arq = os.path.join(PASTA, "sons", "brabo_sino.wav")
        if not os.path.exists(arq):
            arq = SOM_PV
        return arq, _dur(arq)
    arqs = glob.glob(os.path.join(PASTA, "sons", "pv_voz*.wav"))
    arq = random.choice(arqs) if arqs else SOM_PV
    return arq, _dur(arq)


def tocar(arq):
    global ult_toque
    ult_toque = time.time()
    if cfg.get("mudo", False):          # voz silenciada: os avisos continuam aparecendo na tela
        return
    try:
        winsound.PlaySound(arq, winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception as e:
        log("erro ao tocar: %s" % e)


def parar_som():
    global tocando_ate
    try:
        winsound.PlaySound(None, winsound.SND_PURGE)
    except Exception:
        pass
    tocando_ate = 0.0


# ---------------- ignorar ----------------
def ign_set():
    return {str(x).lower().lstrip("@") for x in cfg.get("ignorar", [])}


def pv_ignorado(sender):
    ign = ign_set()
    return (str(getattr(sender, "id", "")) in ign or
            (getattr(sender, "username", "") or "").lower() in ign)


def grupo_ignorado(chat_id):
    return ("g:%s" % chat_id) in ign_set()


def lembrar(chave, nome, tipo):
    global recentes
    recentes = [r for r in recentes if r["chave"] != chave]
    recentes.insert(0, {"chave": chave, "nome": nome, "tipo": tipo, "hora": time.strftime("%H:%M")})
    recentes = recentes[:8]


def ignorar(chave, nome):
    if chave not in cfg["ignorar"]:
        cfg["ignorar"].append(chave)
    cfg["ignorar_nomes"][chave] = nome
    if chave.startswith("g:"):
        pass
    else:
        try:
            pendentes.pop(int(chave), None)
        except Exception:
            pass
    salvar()
    log("IGNORADO: %s" % nome)


def designorar(chave):
    cfg["ignorar"] = [x for x in cfg["ignorar"] if x != chave]
    cfg["ignorar_nomes"].pop(chave, None)
    salvar()
    log("voltou a avisar: %s" % chave)


async def contar_saida(ev):
    """Conta so numeros: conversas (pessoas diferentes que voce respondeu) e on. '/zerar' no PV zera tudo."""
    baixo = (ev.raw_text or "").strip().lower()
    if ev.is_private:
        if baixo.startswith("/zerar"):
            zerar()
        return
    if not ev.is_group:
        return
    inter_atividade()                      # mexeu nos grupos: recomeca a contagem do "parada"
    if ON_RE.search(baixo):
        ev_log("on@%s" % ev.chat_id)
        cont["on"] += 1
        salvar_cont()
        return
    ev_log("grupo")
    rt = getattr(ev.message, "reply_to", None)
    if rt and getattr(rt, "reply_to_msg_id", None):
        alvo = await ev.get_reply_message()
        sid = getattr(alvo, "sender_id", None)
        if sid and sid != meu_id[0]:
            chave = "%s:%s" % (ev.chat_id, sid)
            if chave not in conv_vistas:
                conv_vistas.add(chave)
                cont["conversas"] += 1
                salvar_cont()


# ---------------- telegram ----------------
def ligar_eventos(c):
    @c.on(events.NewMessage(incoming=True))
    async def chegou(ev):
        global ultimo_grupo, interagir_ult
        try:
            if not cfg.get("ligado", True):
                return
            sender = await ev.get_sender()
            if getattr(sender, "bot", False):
                txt = ev.raw_text or ""
                if ev.is_private and "PEDIDO NO GRUPO" in txt and cfg.get("avisar_pedidos", True):
                    arq = SOM_PEDIDO
                    if "tem @" in txt or not os.path.exists(arq):
                        arq = SOM_GRUPO
                    log("PEDIDO NO GRUPO (aviso do bot)")
                    ped["msg"], ped["texto"], ped["novo"] = ev.message, txt, True
                    tocar(arq)
                elif ev.is_private and "BORA INTERAGIR" in txt and cfg.get("avisar_interagir", True):
                    if time.time() - interagir_ult > 60:
                        interagir_ult = time.time()
                        inter["msg"], inter["novo"] = ev.message, True
                        inter["seq"] += 1
                        if inter["seq"] == 1 or cfg.get("interagir_audio_sempre", False):
                            log("BORA INTERAGIR (aviso do bot) - audio")
                            tocar(som_ou(SOM_INTERAGIR, SOM_GRUPO))
                        else:           # continua parada: sem audio, so plim + faixa vermelha com outra ideia
                            inter["texto"] = "Mais 10 minutos sem PV. " + SUGESTOES[(inter["seq"] - 2) % len(SUGESTOES)]
                            log("BORA INTERAGIR (de novo) - faixa vermelha")
                            tocar(som_ou(SOM_PLIM, SOM_GRUPO))
                elif ev.is_private and e_cartao(txt) and cfg.get("avisar_interagir", True):
                    cartoes_novos.append({"id": ev.message.id, "feito": False, "msg": ev.message, "texto": txt})
                    ev_log("cartao")
                    log("CARTAO do robo (assunto/resposta pronta)")
                    tocar(som_ou(SOM_PLIM, SOM_GRUPO))
                elif ev.is_private and "ABRINDO GRUPOS" in txt and cfg.get("avisar_interagir", True):
                    if not inter["vamos"] and inter["seq"] <= 1:
                        inter["vamos"] = True
                        log("ABRINDO GRUPOS (aviso do bot) - audio")
                        tocar(som_ou(SOM_INTERAGIR_VAMOS, SOM_PLIM) or SOM_GRUPO)
                    else:
                        log("ABRINDO GRUPOS (aviso do bot) - plim")
                        tocar(som_ou(SOM_PLIM, SOM_GRUPO))
                return
            if getattr(sender, "id", 0) == 777000:
                return
            dela = (getattr(sender, "username", "") or "").lower()
            e_nossa = dela in [x.lower().lstrip("@") for x in cfg.get("nao_contar_pedido", ["ananeves00", "vanessinhao13", "mariihot"])] \
                or getattr(sender, "id", 0) == meu_id[0]          # pedido de uma de nos (ou de menina da lista) nao conta
            if ev.is_group and not e_nossa and e_pedido_disponivel(ev.raw_text or "") and not getattr(ev.message, "fwd_from", None):
                if time.time() - ult_pedido.get(ev.chat_id, 0) > 90:     # mesmo grupo repetindo em 1 min conta 1 so
                    ult_pedido[ev.chat_id] = time.time()
                    ev_log("pedido@%s" % ev.chat_id)                      # pedido de disponivel em QUALQUER grupo
            if ev.is_private:
                nome = getattr(sender, "first_name", "") or str(ev.chat_id)
                chave = str(getattr(sender, "id", ev.chat_id))
                if pv_ignorado(sender):
                    return
                lembrar(chave, nome, "PV")
                pv_info[ev.chat_id] = {"nome": nome, "user": getattr(sender, "username", None) or ""}
                if not cfg.get("avisar_pv", True):
                    return
                if time.time() - ult_resp.get(ev.chat_id, 0) < cfg.get("conversa_ativa_min", 10) * 60:
                    ult_resp[ev.chat_id] = ult_resp[ev.chat_id]      # conversa ativa: voce acabou de falar, nao avisa
                    log("PV: %s (conversa ativa, sem aviso)" % nome)
                    return
                if ev.chat_id in pv_chegou:
                    if ev.chat_id not in avisou_de_novo:        # chamou de novo sem ser respondido: oferece parar de avisar
                        avisou_de_novo.add(ev.chat_id)
                        pv_de_novo.append({"chave": chave, "nome": nome, "chat_id": ev.chat_id})
                else:
                    pv_chegou[ev.chat_id] = time.time()
                if e_nossa:
                    nao_conta_demora.add(ev.chat_id)             # menina da equipe chamando no PV nao e cliente
                else:
                    nao_conta_demora.discard(ev.chat_id)
                if ev.chat_id not in pendentes:
                    pendentes[ev.chat_id] = time.time()
                    repetiu.discard(ev.chat_id)
                    log("PV: %s te chamou" % nome)
                    if cfg.get("pv_uma_vez", True) and os.path.exists(SOM_PV_UMA_VEZ):
                        cid_novo = ev.chat_id
                        async def avisar_depois():
                            await asyncio.sleep(cfg.get("pv_espera_segundos", 20))
                            if cid_novo in pendentes and cfg.get("ligado", True) and cfg.get("avisar_pv", True):
                                tocar(SOM_PV_UMA_VEZ)
                        asyncio.ensure_future(avisar_depois())
            elif ev.is_group and ev.message.mentioned:
                chat = await ev.get_chat()
                nome = getattr(chat, "title", "") or str(ev.chat_id)
                if grupo_ignorado(ev.chat_id):
                    return
                lembrar("g:%s" % ev.chat_id, nome, "Grupo")
                ev_log("mencao")
                if ev.chat_id not in gpend:
                    gpend[ev.chat_id] = {"nome": nome, "t": time.time(), "msg": ev.id,
                                         "quem": (getattr(sender, "first_name", "") or "alguem"),
                                         "texto": (ev.raw_text or "")[:300]}
                if not cfg.get("avisar_grupos", True):
                    return
                if time.time() - ultimo_grupo > 15 and time.time() > tocando_ate:
                    ultimo_grupo = time.time()
                    log("GRUPO: te responderam/marcaram em %s" % nome)
                    tocar(som_ou(SOM_RESPOSTA, SOM_GRUPO))
        except Exception as e:
            log("erro no evento: %s" % e)

    @c.on(events.MessageEdited(incoming=True))
    async def editou(ev):
        try:
            if not cfg.get("ligado", True) or not ev.is_private:
                return
            sender = await ev.get_sender()
            if not getattr(sender, "bot", False):
                return
            txt = ev.raw_text or ""
            if e_cartao(txt):
                cartoes_novos.append({"id": ev.message.id, "feito": False, "msg": ev.message, "texto": txt})
            elif txt.lstrip().startswith("\u2705"):          # "Mandei em ..." = resolvido
                cartoes_novos.append({"id": ev.message.id, "feito": True, "msg": None, "texto": txt})
        except Exception as e:
            log("erro cartao editado: %s" % e)

    @c.on(events.MessageDeleted())
    async def apagou(ev):
        for i in (getattr(ev, "deleted_ids", None) or []):
            cartoes_novos.append({"id": i, "feito": True, "msg": None, "texto": ""})

    @c.on(events.NewMessage(outgoing=True))
    async def respondeu(ev):
        global recentes
        lidos.pop(ev.chat_id, None)
        try:
            ch_ = await ev.get_chat()
            if not getattr(ch_, "bot", False):
                parado["ult"] = time.time()
                if ev.is_private and ev.chat_id != meu_id[0]:      # Mensagens Salvas nao e atendimento
                    ev_log("pv")
        except Exception:
            parado["ult"] = time.time()
        try:                                   # "pausar criando midia" / "voltei" escritos (ou ditados) nas Mensagens Salvas
            if ev.is_private and ev.chat_id == meu_id[0]:
                tx = (ev.raw_text or "").strip()
                if not tx and (getattr(ev.message, "voice", None) or getattr(ev.message, "audio", None)):
                    tx = (await transcrever_audio(ev.message)).strip()          # audio -> texto (precisa Telegram Premium)
                    log("PAUSA por audio: %s" % tx[:60])
                if re.match(r"(?i)^[\s\W]*pausa(r)?\b", tx):
                    iniciar_pausa(re.sub(r"(?i)^[\s\W]*pausa(r)?[\s:,.!-]*", "", tx))
                elif re.match(r"(?i)^[\s\W]*volte[ií]\b", tx):
                    terminar_pausa()
                return
        except Exception as e:
            log("erro comando pausa: %s" % e)
        ult_resp[ev.chat_id] = time.time()
        t0 = pv_chegou.pop(ev.chat_id, None)
        avisou_de_novo.discard(ev.chat_id)
        if t0 and time.time() - t0 >= LIMITE_DEMORA and ev.chat_id not in nao_conta_demora:
            cont["demorou"] += 1
            ev_log("demorou")
            salvar_cont()
            log("atendimento demorado: cliente esperou %d min" % int((time.time() - t0) / 60))
        # respondeu = sai da lista de quem espera
        recentes = [r for r in recentes if r["chave"] not in (str(ev.chat_id), "g:%s" % ev.chat_id)]
        gpend.pop(ev.chat_id, None)
        repetiu.discard(ev.chat_id)
        if pendentes.pop(ev.chat_id, None) is not None:
            log("respondeu -> alerta desse chat parou")
        try:
            await contar_saida(ev)
        except Exception as e:
            log("erro ao contar: %s" % e)

    @c.on(events.MessageRead(inbox=True))
    async def abriu(ev):
        try:
            if pendentes.pop(ev.chat_id, None) is not None:
                lidos[ev.chat_id] = time.time()
                log("abriu a conversa -> alerta parou (se nao responder, apita de novo)")
        except Exception:
            pass


def ultima_atividade():
    """Ultima vez que a pessoa mandou algo (PV, grupo ou on) em QUALQUER das duas contas."""
    ult = 0
    for nome in ("eventos.log", "eventos_vanessinha.log"):
        try:
            with open(os.path.join(PASTA, nome), "rb") as f:
                f.seek(0, 2)
                tam = f.tell()
                f.seek(max(0, tam - 4000))
                linhas = f.read().decode("utf-8", "ignore").splitlines()
            for l in reversed(linhas):
                p = l.split()
                if len(p) == 2 and p[0].isdigit() and p[1].split("@")[0] in ("pv", "grupo", "on"):
                    ult = max(ult, int(p[0]))
                    break
        except Exception:
            pass
    return ult


async def transcrever_audio(msg):
    """Audio -> texto usando a transcricao do Telegram Premium da propria conta."""
    try:
        from telethon.tl import functions
        r = None
        for _ in range(8):
            r = await cliente(functions.messages.TranscribeAudioRequest(peer=msg.peer_id, msg_id=msg.id))
            if not r.pending and r.text:
                return r.text
            await asyncio.sleep(2)
        return (r.text if r else "") or ""
    except Exception as e:
        log("erro ao transcrever audio: %s" % e)
        return ""


def anotar_registro(tipo, detalhe=""):
    """Manda uma linha curta (ligou / desligou / clicou no bot) pro caderninho central da Ana. Falha em silencio.
    Le registro.json desta pasta (url + chave). Nao manda tela, conversa nem texto digitado."""
    def _envia():
        try:
            import urllib.request
            try:
                with open(os.path.join(PASTA, "registro.json"), encoding="utf-8") as f:
                    c = json.load(f)
            except Exception:
                c = {"url": "https://captivating-mercy-production-669d918c.up.railway.app", "chave": "YXmB6yAoa819a9KYh0gQ7SW21lzbuLYD"}
            try:
                quem = open(os.path.join(PASTA, "computador.txt"), encoding="utf-8").read().strip()
            except Exception:
                quem = "?"
            corpo = json.dumps({"quem": quem, "conta": CONTA, "tipo": tipo, "detalhe": str(detalhe)[:200]}).encode("utf-8")
            req = urllib.request.Request(c["url"].rstrip("/") + "/anotar", data=corpo, method="POST",
                                         headers={"X-Chave-Escrita": c["chave"], "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass
    try:
        threading.Thread(target=_envia, daemon=True).start()
    except Exception:
        pass


def enviar_bot_resumo(txt):
    """NAO manda mais nada pro Telegram (a Ana pergunta quando quiser). So anota ligou/desligou em atividade.log desta pasta."""
    try:
        if txt[:1] in ("\U0001F7E2", "\U0001F534", "\u26A0"):
            anotar_registro({"\U0001F7E2": "ligou", "\U0001F534": "desligou"}.get(txt[:1], "turno_aberto"), txt.replace("\n", " ")[:160])
            with open(os.path.join(PASTA, "atividade.log"), "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), txt.replace("\n", " ")))
    except Exception:
        pass


ARQ_TURNO = os.path.join(PASTA, "turno_aberto%s.json" % SUF)


def aviso_ligou(nome):
    """Avisa a Ana (bot privado) que alguem ligou o Alerta. Guarda o turno aberto pra saber se ele fechou sem desligar."""
    try:
        with open(ARQ_TURNO, "w", encoding="utf-8") as f:
            json.dump({"nome": nome, "ini": time.time()}, f)
    except Exception:
        pass
    enviar_bot_resumo("\U0001F7E2 %s ligou o Alerta (%s) as %s" % (nome or "?", CONTA, time.strftime("%H:%M")))


def aviso_desligou(nome, ini):
    """Avisa a Ana que o turno foi encerrado de forma normal (botao DESLIGAR), com o tempo que ficou ligado."""
    try:
        os.remove(ARQ_TURNO)
    except Exception:
        pass
    seg = max(0, int(time.time() - ini))
    enviar_bot_resumo("\U0001F534 %s desligou o Alerta (%s) as %s. Ficou ligado %dh%02dmin"
                      % (nome or "?", CONTA, time.strftime("%H:%M"), seg // 3600, (seg % 3600) // 60))


def aviso_turno_anterior():
    """Ao abrir: se o turno anterior ficou aberto (fechou sem DESLIGAR, caiu ou o notebook desligou), avisa a Ana."""
    try:
        with open(ARQ_TURNO, encoding="utf-8") as f:
            d = json.load(f)
        os.remove(ARQ_TURNO)
        ini = datetime.fromtimestamp(d.get("ini", time.time()))
        enviar_bot_resumo("\u26A0\uFE0F O Alerta de %s (%s), ligado as %s, NAO foi desligado direito "
                          "(fechou, caiu ou o notebook desligou). Abriu de novo as %s"
                          % (d.get("nome") or "?", CONTA, ini.strftime("%d/%m %H:%M"), time.strftime("%H:%M")))
    except Exception:
        pass


nao_conta_demora = set()      # chats de PV que nao contam como cliente esperando (as meninas)


def iniciar_pausa(motivo):
    motivo = (motivo or "").strip() or "sem motivo"
    if pausa["ativa"]:
        return
    pausa.update(ativa=True, ini=time.time(), motivo=motivo, lembrou=time.time())
    ev_log("pausa_ini@" + re.sub(r"\s+", "_", motivo)[:40])
    log("PAUSA: %s" % motivo)


def terminar_pausa():
    if pausa["ativa"]:
        ev_log("pausa_fim")
        log("PAUSA terminou (%d min)" % int((time.time() - pausa["ini"]) / 60))
        pausa["ativa"] = False
        parado["ult"] = time.time()


def parado_tick(agora):
    """Conta quanto tempo a conta ficou SEM MANDAR NADA (so no horario de trabalho: hora_ini a hora_fim, padrao 18h as 5h)."""
    ini, fim = cfg.get("hora_ini", 18), cfg.get("hora_fim", 5)
    desloc = fim * 3600 if ini > fim else 0
    noite = datetime.fromtimestamp(agora - desloc).strftime("%Y%m%d")
    if parado["noite"] != noite:                 # virou a noite de trabalho: recomeca
        salvar_hist()
        parado["noite"], parado["seg"] = noite, 0
        salvar_cont()
    if parado["ult"] == 0.0:
        parado["ult"] = agora
    if pausa["ativa"]:                           # em pausa: o relogio do "parado" nao anda
        parado["ult"] = agora
        return
    h = datetime.fromtimestamp(agora).hour
    trabalhando = (h >= ini or h < fim) if ini > fim else (ini <= h < fim)
    if cfg.get("ligado", True) and trabalhando and agora - parado["ult"] > PARADO_LIM:
        parado["seg"] += 1
        if parado["seg"] % 60 == 0:
            salvar_cont()
            salvar_hist()


def parado_texto():
    m = parado["seg"] // 60
    return "%dh%02d" % (m // 60, m % 60) if m >= 60 else "%dmin" % m


async def laco():
    global tocando_ate, ultimo_pv, tentativa_pv, post_prox, post_pend, post_ult
    while True:
        await asyncio.sleep(1)
        agora = time.time()
        try:
            parado_tick(agora)
        except Exception:
            pass
        if cfg.get("postagens_van", False) and cfg.get("ligado", True):
            if post_prox == 0.0:
                post_prox = agora + POST_INTERVALO
            if not post_pend and agora >= post_prox:
                post_pend = True
                post_ult = 0.0
            if post_pend and agora - post_ult >= POST_REPETIR and agora - ult_toque > 6:
                post_ult = agora
                log("LEMBRETE: postagens da Vanessinha")
                tocar(SOM_POSTAGENS)
        else:
            post_prox = 0.0
            post_pend = False
        uma_vez = cfg.get("pv_uma_vez", True) and os.path.exists(SOM_PV_UMA_VEZ)
        if uma_vez and cfg.get("ligado", True) and cfg.get("avisar_pv", True):
            # cliente esperando e voce nao respondeu: toca mais UMA vez depois de uns 3 min
            for cid, t0 in list(pendentes.items()):
                if cid not in repetiu and agora - t0 >= PV_REPETE_SEG + 20 and agora > tocando_ate:
                    repetiu.add(cid)
                    log("PV ainda sem resposta -> toca de novo (1 vez)")
                    tocar(SOM_PV_UMA_VEZ)
        for cid, quando in list(lidos.items()):
            if uma_vez:
                if agora - quando >= PV_REPETE_SEG:      # abriu a conversa e nao respondeu
                    lidos.pop(cid, None)
                    if cfg.get("ligado", True) and cfg.get("avisar_pv", True) and cid not in repetiu:
                        pendentes[cid] = agora
                        repetiu.add(cid)
                        log("abriu e nao respondeu -> toca de novo (1 vez)")
                        tocar(SOM_PV_UMA_VEZ)
                continue
            if agora - quando >= cfg.get("lembrar_apos_ler_segundos", 300):
                lidos.pop(cid, None)
                if cfg.get("ligado", True) and cfg.get("avisar_pv", True):
                    pendentes[cid] = agora
                    log("abriu e nao respondeu -> apita de novo")
        if pendentes and cfg.get("ligado", True) and cfg.get("avisar_pv", True):
            if cfg.get("pv_uma_vez", True) and os.path.exists(SOM_PV_UMA_VEZ):
                continue
            if cfg.get("som_suave") and tentativa_pv in (1, 2):
                intervalo = cfg.get("suave_espera_segundos", 60)
            else:
                intervalo = cfg.get("escalar_apos_segundos", 30) if tentativa_pv == 1 else cfg["repetir_segundos"]
            if ultimo_pv == 0.0 or (agora >= tocando_ate and agora - ultimo_pv >= intervalo):
                ultimo_pv = agora
                arq, dur = escolher_pv(tentativa_pv)
                tentativa_pv += 1
                tocando_ate = agora + dur
                log("tocando alerta do PV: %s (%d esperando)" % (os.path.basename(arq), len(pendentes)))
                tocar(arq)
        else:
            if tocando_ate and agora < tocando_ate:
                parar_som()
            ultimo_pv = 0.0
            tentativa_pv = 0


ARQ_OI = os.path.join(PASTA, "oi_ultimo.txt")      # as duas contas combinam por aqui pra nao darem oi juntas
PAUSA_ENTRE_CONTAS = 300                              # segundos


def reservar_oi():
    """Quanto falta (s) pra essa conta poder dar oi: espera a outra conta terminar o dela. Ja reserva a vez."""
    try:
        with open(ARQ_OI) as f:
            ult = float(f.read().strip() or 0)
    except Exception:
        ult = 0.0
    agora = time.time()
    espera = max(0.0, ult + PAUSA_ENTRE_CONTAS - agora)
    if espera > 0:
        espera += random.uniform(20, 90)
    try:
        with open(ARQ_OI, "w") as f:
            f.write(str(agora + espera))
    except Exception:
        pass
    return espera


def abrir_no_telegram():
    """Abre no Telegram Desktop quem esta esperando: primeiro o PV mais antigo, depois o grupo mais antigo."""
    url = None
    try:
        if pendentes:
            cid = min(pendentes, key=pendentes.get)
            info = pv_info.get(cid, {})
            if info.get("user"):
                url = "tg://resolve?domain=%s" % info["user"]
            else:
                url = "tg://user?id=%d" % cid
        elif gpend:
            cid = min(gpend, key=lambda k: gpend[k]["t"])
            msg = gpend[cid].get("msg")
            canal = str(cid)
            canal = canal[4:] if canal.startswith("-100") else canal.lstrip("-")
            url = "tg://privatepost?channel=%s&post=%s" % (canal, msg) if msg else "tg://resolve"
        if url:
            log("abrindo no Telegram: %s" % url)
            os.startfile(url)
    except Exception as e:
        log("nao consegui abrir o Telegram: %s" % e)


async def mandar_oi(espera=0.0):
    """Manda /ligar e /oi para o robo dos grupos (o robo faz o resto), depois da pausa combinada."""
    bot = cfg.get("bot_grupos", "dini_grupos_bot")
    if espera > 0:
        log("Oi nos grupos: esperando %d s pra nao coincidir com a outra conta." % espera)
        await asyncio.sleep(espera)
    await cliente.send_message(bot, "/ligar")
    await asyncio.sleep(3)
    await cliente.send_message(bot, "/oi")
    log("Oi nos grupos pedido ao robo (%s)." % bot)


_trava = []


def so_uma_vez():
    """Impede abrir o mesmo Alerta duas vezes (ex.: abriu com o Windows e a pessoa clicou no atalho de novo)."""
    import socket
    porta = 47810 + {"aninha": 0, "vanessinha": 1}.get(_k, 2 + sum(map(ord, _k)) % 40)   # cada conta tem a sua porta
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", porta))
    except OSError:
        print("\nO Alerta de %s JA ESTA ABERTO neste computador (veja na barra do Windows). Nao precisa abrir de novo." % CONTA)
        time.sleep(6)
        os._exit(0)
    _trava.append(s)


def ligar_robo(tentativas=6):
    """Liga o robo dos grupos sozinho quando o turno comeca: ninguem precisa lembrar de mandar /ligar. Tenta de novo se o Telegram ainda nao conectou."""
    if _k not in ("aninha", "vanessinha") and not cfg.get("bot_grupos"):
        return      # conta de amiga: o robo dos grupos e so das donas
    try:
        if loop_tg[0] is not None and cliente is not None:
            bot = cfg.get("bot_grupos", "dini_grupos_bot")
            asyncio.run_coroutine_threadsafe(cliente.send_message(bot, "/ligar"), loop_tg[0])
            log("Robo dos grupos: /ligar enviado sozinho (inicio do turno)")
            return
    except Exception as e:
        log("erro ao ligar o robo: %s" % e)
    if tentativas > 0:
        t = threading.Timer(10, ligar_robo, args=(tentativas - 1,))
        t.daemon = True
        t.start()


async def principal(loop):
    global cliente
    loop_tg[0] = loop
    cliente = TelegramClient(SESSAO,
                             int(cfg["api_id"]), cfg["api_hash"], loop=loop)
    ligar_eventos(cliente)
    await cliente.start()
    eu = await cliente.get_me()
    meu_id[0] = eu.id
    log("Alerta %s LIGADO na conta de %s." % (CONTA, eu.first_name or "voce"))
    tocar(SOM_GRUPO)
    asyncio.ensure_future(laco())
    await cliente.run_until_disconnected()


def thread_telegram():
    while True:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(principal(loop))
        except Exception as e:
            log("caiu (%s). Tentando de novo em 10s..." % e)
            time.sleep(10)


# ---------------- painel ----------------
class Painel:
    VERDE, CINZA, VERM = "#2e7d32", "#9e9e9e", "#c62828"
    COR = {"aninha": "#d81b60", "vanessinha": "#8e24aa"}

    def __init__(self):
        self.root = tk.Tk()
        r = self.root
        r.title("Alerta - %s" % CONTA)
        self.sw, self.sh = r.winfo_screenwidth(), r.winfo_screenheight()
        self.larg = 280
        r.attributes("-topmost", True)
        self._livre_desde = time.time()
        r.protocol("WM_DELETE_WINDOW", self.sair)
        cor = self.COR.get(_k, "#d81b60")

        self.cab = tk.Label(r, text=CONTA.upper(), bg=cor, fg="white", font=("Arial", 13, "bold"), pady=3)
        self.cab.pack(fill="x")

        self.faixa = tk.Label(r, text="", bg=self.VERM, fg="white", font=("Arial", 11, "bold"),
                              justify="left", anchor="w", padx=8, pady=4, wraplength=self.larg - 24)
        self.faixa_vis = False
        self.faixa.config(cursor="hand2")
        self.faixa.bind("<Button-1>", lambda e: self.ao_clicar_faixa())

        self.contador = tk.Label(r, text="", font=("Arial", 12, "bold"), fg="#444", pady=2)
        self.contador.pack(fill="x")
        self.l_demora = tk.Label(r, text="")            # nao aparece na tela: so entra no resumo do fim do dia
        tk.Button(r, text="ZERAR CONTADORES", font=("Arial", 8, "bold"), bg="#eeeeee", relief="groove",
                  command=self.zerar_ui).pack(pady=(2, 4))
        self.status = tk.Label(r, text="", font=("Arial", 8), fg="#777")

        linha = tk.Frame(r)
        linha.pack(fill="x", padx=8, pady=(2, 2))
        self.b_mestre = tk.Button(linha, font=("Arial", 11, "bold"), height=1, fg="white",
                                  command=lambda: self.alternar("ligado"))
        self.b_mestre.pack(side="left", expand=True, fill="x", padx=(0, 2))
        tk.Button(linha, text="PARAR O SOM", font=("Arial", 11, "bold"), height=1, bg="#ff9800",
                  command=self.parar).pack(side="left", expand=True, fill="x", padx=(2, 0))

        self.b_pausa = tk.Button(r, text="PAUSAR (preciso sair)", font=("Arial", 10, "bold"), bg="#fbc02d", fg="#222",
                                 command=self.pausa_clique)
        self.b_pausa.pack(fill="x", padx=8, pady=(2, 2))
        self.l_pausa = tk.Label(r, text="", font=("Arial", 9, "bold"), fg="#8d6e00")

        self.b_mais = tk.Button(r, text="mais  v", font=("Arial", 8), relief="flat", pady=0,
                                command=self.alternar_mais)
        self.b_mais.pack(pady=(0, 2))
        self.f_mais = tk.Frame(r)
        self.mais_vis = False
        m = self.f_mais

        lin2 = tk.Frame(m)
        lin2.pack(fill="x", padx=8)
        self.b_pv = tk.Button(lin2, font=("Arial", 9, "bold"), fg="white", command=lambda: self.alternar("avisar_pv"))
        self.b_pv.pack(side="left", expand=True, fill="x", padx=(0, 2))
        self.b_gr = tk.Button(lin2, font=("Arial", 9, "bold"), fg="white", command=lambda: self.alternar("avisar_grupos"))
        self.b_gr.pack(side="left", expand=True, fill="x", padx=(2, 0))
        self.b_mudo = tk.Button(m, font=("Arial", 9, "bold"), fg="white", command=lambda: self.alternar("mudo"))
        self.b_mudo.pack(fill="x", padx=8, pady=2)
        tk.Button(m, text="RECOMENDAÇÕES DO DIA", font=("Arial", 9, "bold"), bg="#e3f2fd",
                  command=self.recomendacoes).pack(fill="x", padx=8, pady=2)
        self.b_min = tk.Button(m, font=("Arial", 9, "bold"), fg="white", command=lambda: self.alternar_min())
        self.b_min.pack(fill="x", padx=8, pady=2)
        self.b_som = tk.Button(m, font=("Arial", 9, "bold"), fg="white", command=lambda: self.alternar("som_suave"))
        self.b_som.pack(fill="x", padx=8, pady=2)
        self.b_post = tk.Button(m, font=("Arial", 9, "bold"), fg="white", command=self.alternar_post)
        self.b_post.pack(fill="x", padx=8, pady=(0, 2))
        self.b_fiz = tk.Button(m, text="FIZ (postei)", font=("Arial", 9, "bold"), bg="#1565c0", fg="white",
                               command=self.fiz_post)
        self.b_fiz.pack(fill="x", padx=8, pady=(0, 2))
        self.l_parada = tk.Label(m, text="", anchor="w", font=("Arial", 9, "bold"), fg="#555")
        if cfg.get("mostrar_parado", _k in ("aninha", "vanessinha")):      # so as donas veem; as outras contas ficam sem
            self.l_parada.pack(fill="x", padx=8, pady=(0, 2))
        tk.Label(m, text="Esperando resposta:", anchor="w", font=("Arial", 8, "bold")).pack(fill="x", padx=8)
        self.f_rec = tk.Frame(m)
        self.f_rec.pack(fill="x", padx=8)
        tk.Label(m, text="Ignorados (VOLTAR = avisar de novo):", anchor="w",
                 font=("Arial", 8, "bold")).pack(fill="x", padx=8, pady=(4, 0))
        self.f_ign = tk.Frame(m)
        self.f_ign.pack(fill="x", padx=8, pady=(0, 6))

        self.ajustar()
        r.after(300, self.ajustar)
        r.after(1200, self.ajustar)
        r.after(1500, self.rotina_do_dia)
        self.sig = None
        self.ultimo_topo = 0.0
        self.atualizar()

    def zerar_ui(self):
        """Botao pra comecar um turno novo: zera os numeros (so apos confirmar)."""
        try:
            from tkinter import messagebox
            if messagebox.askyesno("Zerar contadores", "Zerar os números de interação, disponível e atendimento demorado?",
                                   parent=self.root):
                zerar()
                self.atualizar(True)
        except Exception as e:
            log("erro ao zerar: %s" % e)

    def sair(self):
        """O X NAO desliga mais o Alerta: so minimiza (evita desligar sem querer). Pra desligar de verdade, desligar o notebook."""
        log("X apertado: janela minimizada, alerta continua ligado")
        try:
            self.root.iconify()
        except Exception as e:
            log("erro ao minimizar: %s" % e)

    def _registrar_nome(self, nome):
        """Guarda quem esta trabalhando (resumo + diario) e mostra 'Boas vendas!' por 2 segundos."""
        nome = (nome or "").strip()
        if not nome:
            return False
        quem[0] = nome
        nomes = [n for n in cfg.get("nomes", []) if n != nome] + [nome]
        cfg["nomes"] = nomes[-6:]
        cfg["quem_ultimo"] = nome
        salvar()
        ev_log("turno@%s" % re.sub(r"\s+", "_", nome))
        aviso_ligou(nome)
        ligar_robo()
        try:
            self.cab.config(text="%s - %s" % (CONTA.upper(), nome.upper()))
        except Exception:
            pass
        try:
            b = tk.Toplevel(self.root)
            b.overrideredirect(True)
            b.attributes("-topmost", True)
            cor = self.COR.get(_k, "#d81b60")
            tk.Label(b, text="Boas vendas!", bg=cor, fg="white", font=("Arial", 30, "bold"), padx=50, pady=24).pack()
            b.update_idletasks()
            w, h = b.winfo_reqwidth(), b.winfo_reqheight()
            b.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), max(0, (self.sh - h) // 2)))
            b.after(2000, b.destroy)
        except Exception:
            pass
        return True

    def _campo_nome(self, pai, ao_escolher):
        """Bloco 'Quem esta trabalhando?': botoes com os nomes ja usados + campo pra escrever."""
        f = tk.Frame(pai, padx=20, pady=6)
        tk.Label(f, text="Quem está trabalhando?", font=("Arial", 16, "bold")).pack(pady=(4, 2))

        def escolher(nome):
            if self._registrar_nome(nome):
                ao_escolher()
        ult = cfg.get("quem_ultimo", "")
        for n in sorted(cfg.get("nomes", []), key=lambda x: x != ult):
            tk.Button(f, text=n, font=("Arial", 14, "bold"), bg="#fce4ec", pady=4,
                      command=lambda n=n: escolher(n)).pack(fill="x", pady=(4, 0))
        tk.Label(f, text="Outra pessoa? Escreva o nome:", font=("Arial", 12)).pack(pady=(8, 2))
        e = tk.Entry(f, font=("Arial", 15), justify="center")
        e.pack(fill="x")
        e.bind("<Return>", lambda ev: escolher(e.get()))
        tk.Button(f, text="OK", font=("Arial", 15, "bold"), bg="#2e7d32", fg="white", pady=4,
                  command=lambda: escolher(e.get())).pack(fill="x", pady=(8, 4))
        f._entry = e
        return f

    def perguntar_quem(self, depois=None):
        """So o nome (usado quando a pessoa aperta LIGAR pra comecar outro turno)."""
        try:
            t = tk.Toplevel(self.root)
            t.title("Quem está trabalhando?")
            t.attributes("-topmost", True)
            t.protocol("WM_DELETE_WINDOW", lambda: None)

            def feito():
                t.destroy()
                if depois:
                    depois()
            f = self._campo_nome(t, feito)
            f.pack(fill="x", padx=10, pady=10)
            t.update_idletasks()
            w, h = max(380, t.winfo_reqwidth()), t.winfo_reqheight()
            t.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), max(0, (self.sh - h) // 2)))
            try:
                t.grab_set()
                f._entry.focus_force()
            except Exception:
                pass
        except Exception as ex:
            log("erro perguntar_quem: %r" % (ex,))
            if depois:
                depois()

    def _itens_rotina(self):
        h = datetime.now().hour
        saud = "bom dia" if 5 <= h < 12 else ("boa tarde" if 12 <= h < 18 else "boa noite")
        return [
                ("#1565c0", "1  ALERTA LIGADO", "Confira o botão verde. A janela PRETA: pode MINIMIZAR (traço),\nmas NUNCA feche no X, senão o Alerta para!"),
                ("#d81b60", "2  " + saud.upper(), "Dar " + saud + " pra todos os grupos pelo robô\n(mande /ligar e depois /oi pra ele)"),
                ("#6a1b9a", "3  STATUS", "Postar status."),
                ("#ef6c00", "4  PV", "Responder quem chama no PV."),
                ("#2e7d32", "5  GRUPOS", "Responder os avisos e puxar assunto. Ninguém chamou?\nÉ hora de criar oportunidade: poste, puxe assunto e mande seu \"on\".\nCansou da voz? Pode SILENCIAR (botão em \"mais\"), mas NUNCA desligue durante o trabalho."),
                ("#3949ab", "6  AVISOS DOS GRUPOS", "Quando um grupo precisar de você, o Alerta toca e mostra um cartão.\nResponda pelos botões do cartão. Se não der naquele momento,\ntoque em Pular: cada grupo é uma chance nova de venda."),
                ("#c62828", "7  CLIENTE QUE\n    CHAMA DE NOVO", "Se o mesmo cliente chamar mais de uma vez sem resposta, o Alerta pergunta\nse você quer continuar sendo avisada. Se estiver ocupada com ele em outro lugar,\ntoque em NÃO AVISAR MAIS ESSE CLIENTE. Fica a seu critério, só lembre\nde voltar nele depois: cliente que chama duas vezes está querendo comprar."),
                ("#f9a825", "8  PAUSAR", "Precisou sair? Clique em PAUSAR e escreva o motivo.\nQuando voltar, clique em VOLTEI.\nIsso mantém o nosso tempo organizado."),
                ("#00838f", "9  CONTADORES", "Interação nos grupos = quantas vezes você respondeu.\nDisponível = quantos \"on\" você mandou."),
                ("#ad1457", "10  ENCERRAMENTO", "Terminou? Clique em DESLIGAR.\nVai aparecer o resumo do seu dia: LEIA com calma.\nPor fim, clique em ZERAR CONTADORES E ENCERRAR."),
            ]

    def recomendacoes(self, i=0, janela=None):
        """Recomendacoes do dia, UMA POR VEZ (VOLTAR / PROXIMO)."""
        try:
            itens = self._itens_rotina()
            if janela is None or not janela.winfo_exists():
                janela = tk.Toplevel(self.root)
                janela.title("Recomendações")
                janela.attributes("-topmost", True)
            for w in janela.winfo_children():
                w.destroy()
            c_item, tit, txt = itens[i]
            tk.Label(janela, text="%d de %d" % (i + 1, len(itens)), font=("Arial", 11), fg="#666666").pack(pady=(10, 0))
            tk.Label(janela, text=tit.replace("\n    ", " "), bg=c_item, fg="#222222" if c_item == "#f9a825" else "white",
                     font=("Arial", 22, "bold"), padx=30, pady=14).pack(fill="x", padx=20, pady=8)
            tk.Label(janela, text=txt, font=("Arial", 16), justify="left", padx=30, pady=10, wraplength=560).pack()
            bar = tk.Frame(janela)
            bar.pack(fill="x", padx=20, pady=(6, 16))
            if i > 0:
                tk.Button(bar, text="VOLTAR", font=("Arial", 14, "bold"), pady=6,
                          command=lambda: self.recomendacoes(i - 1, janela)).pack(side="left", expand=True, fill="x", padx=(0, 4))
            if i < len(itens) - 1:
                tk.Button(bar, text="PRÓXIMO", font=("Arial", 14, "bold"), bg="#2e7d32", fg="white", pady=6,
                          command=lambda: self.recomendacoes(i + 1, janela)).pack(side="left", expand=True, fill="x", padx=(4, 0))
            else:
                tk.Button(bar, text="TERMINEI, BORA!", font=("Arial", 14, "bold"), bg="#2e7d32", fg="white", pady=6,
                          command=janela.destroy).pack(side="left", expand=True, fill="x")
            janela.update_idletasks()
            w, h = max(640, janela.winfo_reqwidth()), janela.winfo_reqheight()
            janela.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), max(0, (self.sh - h) // 2)))
            janela.lift()
            self._rec = janela
            try:
                janela.grab_set()                 # a Rotina (que trava o resto) deixa esta janela receber os cliques
            except Exception:
                pass
        except Exception as e:
            log("erro recomendacoes: %r" % (e,))

    def rotina_do_dia(self):
        """Abertura: EVITE + regras bem curtas + guia opcional. O nome so aparece depois de alguns segundos
        (pra pessoa ler antes). Escrever o nome fecha a janela e mostra 'Boas vendas!'."""
        try:
            t = tk.Toplevel(self.root)
            t.title("Alerta de trabalho")
            t.attributes("-topmost", True)
            t.protocol("WM_DELETE_WINDOW", lambda: None)
            cor = self.COR.get(_k, "#d81b60")
            AM = "#fff176"
            ev = tk.Frame(t, bg=AM, padx=14, pady=8)
            ev.pack(fill="x")
            tk.Label(ev, text="EVITE:", bg=AM, fg="#222222", font=("Arial", 15, "bold"), anchor="w").pack(fill="x")
            for txt_ev in ("Jogos",
                           "Redes sociais que não fazem parte do trabalho (TikTok, etc.)",
                           "Conversas paralelas que não agregam ao seu trabalho"):
                lin_ev = tk.Frame(ev, bg=AM)
                lin_ev.pack(fill="x")
                tk.Label(lin_ev, text="X", bg=AM, fg="#d50000", font=("Arial", 15, "bold"), width=2).pack(side="left")
                tk.Label(lin_ev, text=txt_ev, bg=AM, fg="#222222", font=("Arial", 13), anchor="w").pack(side="left")
            tk.Label(t, text="ALERTA DE TRABALHO - %s" % CONTA.upper(), bg=cor, fg="white",
                     font=("Arial", 16, "bold"), pady=6).pack(fill="x")
            regras = [
                ("#1565c0", "Ele te guia: é só seguir os avisos. Cada vez que ele PISCAR ou FALAR, tem serviço pra você."),
                ("#c62828", "Não feche no X (nem a janela preta): só MINIMIZE. Cansou da voz? Silencie, mas deixe ligado."),
                ("#f9a825", "Saiu ou tem outro compromisso? Clique em PAUSAR. Ao voltar, clique em VOLTEI."),
                ("#ad1457", "Finalizou o dia? Clique em DESLIGAR: aparece o resumo do seu dia. Leia com atenção e zere na sequência."),
            ]
            for c_r, txt_r in regras:
                lin = tk.Frame(t)
                lin.pack(fill="x", padx=14, pady=2)
                tk.Frame(lin, bg=c_r, width=8).pack(side="left", fill="y")
                tk.Label(lin, text=txt_r, font=("Arial", 12), justify="left", anchor="w", wraplength=560,
                         padx=10).pack(side="left", fill="x")
            tk.Label(t, text="Evitar distrações nos ajuda a ter um dia mais satisfatório.\nEsta é a nossa principal fonte de renda.",
                     font=("Arial", 12, "bold"), fg=cor, justify="center").pack(pady=(6, 2))
            tk.Button(t, text="Em caso de dúvida: guia das automações (clique aqui)", font=("Arial", 11),
                      relief="flat", fg="#1565c0", cursor="hand2", command=self.recomendacoes).pack(pady=(2, 4))
            area_nome = tk.Frame(t)
            area_nome.pack(fill="x")

            def centralizar():
                t.update_idletasks()
                w, h = max(600, t.winfo_reqwidth()), t.winfo_reqheight()
                h = min(h, self.sh - 60)
                # duas contas abrem juntas: Aninha na esquerda, Vanessinha na direita (nao brigam pelo mesmo lugar)
                x = 6 if _k == "aninha" else max(0, self.sw - w - 6)
                t.geometry("%dx%d+%d+%d" % (w, h, x, 6))
            centralizar()

            def mostrar_nome():
                try:
                    if not t.winfo_exists():
                        return
                    def fechar_tudo():
                        try:
                            rec = getattr(self, "_rec", None)
                            if rec is not None and rec.winfo_exists():
                                try:
                                    rec.grab_release()
                                except Exception:
                                    pass
                                rec.iconify()          # guia fica minimizado, pra ver depois se quiser
                        except Exception:
                            pass
                        try:
                            t.grab_release()
                        except Exception:
                            pass
                        t.destroy()
                    f = self._campo_nome(area_nome, fechar_tudo)
                    f.pack(fill="x", padx=20, pady=(0, 8))
                    centralizar()
                    if _k == "aninha":
                        f._entry.focus_force()          # so uma conta puxa o cursor; a outra a pessoa clica
                except Exception as e2:
                    log("erro campo nome: %r" % (e2,))
            hoje = time.strftime("%Y-%m-%d")
            espera = 6000 if cfg.get("rotina_dia") != hoje else 2500     # 1o turno do dia: tempo cheio pra ler
            cfg["rotina_dia"] = hoje
            salvar()
            t.after(espera, mostrar_nome)
            try:
                t.grab_set()
            except Exception:
                pass
        except Exception as e:
            print("rotina erro", e)

    def ao_clicar_faixa(self):
        if pendentes:
            abrir_no_telegram()
        elif gpend:
            self.responder_grupo()

    def clicar_botao(self, msg, trecho, fecha=None):
        """Aperta, pelo Alerta, um botao da mensagem do robo (o mesmo que tocar la no Telegram)."""
        anotar_registro("bot_clique", trecho)
        try:
            if loop_tg[0] is None or msg is None:
                return
            asyncio.run_coroutine_threadsafe(msg.click(filter=lambda b: trecho in (b.text or "")), loop_tg[0])
            log("clicou no robo: %s" % trecho)
        except Exception as e:
            log("erro clicar_botao: %r" % (e,))
        if fecha is not None:
            try:
                fecha.destroy()
            except Exception:
                pass

    FUNDO = "#fff8fb"

    def cor_botao(self, txt):
        """Cor do botao pelo que ele faz: verde = ir, azul = trocar, cinza = pular/ocupada."""
        baixo = txt.lower()
        if any(k in baixo for k in ("sim", "responder", "mandar", "vamos")):
            return "#2e7d32"
        if any(k in baixo for k in ("mudar", "banco", "outro")):
            return "#1565c0"
        return "#757575"

    def posicionar(self, t, desloc=0, largura=480):
        t.update_idletasks()
        w, h = max(largura, t.winfo_reqwidth() or largura), t.winfo_reqheight() or 260
        esq, topo, dir_, baixo = self.area_util()
        t.geometry("%dx%d+%d+%d" % (w, h, esq + self.larg + 14 + desloc, max(topo, baixo - h - 4 - desloc)))

    @staticmethod
    def limpar_texto(corpo):
        """Tira da mensagem do robo o que o Tkinter nao desenha direito (emoji, caixinhas, riscos, markdown)."""
        linhas = []
        for l in (corpo or "").replace("**", "").replace("__", "").replace("`", "").replace("\u00b7", " - ").splitlines():
            l = "".join(c for c in l if c.isalnum() or c == " " or c in ".,;:!?@#&()+-/=\"'$%")
            l = re.sub(r" {2,}", " ", l).strip(" \u2502|")
            if not l.strip() or not any(ch.isalnum() for ch in l):
                continue                                  # linha so de risco/caixa/separador
            linhas.append(l.strip())
        return linhas

    def quadro_bot(self, titulo, corpo, msg, cor, so_estes=None, desloc=0):
        """Cartao grande na tela com os botoes do robo (Sim, vamos / To ocupada / ...)."""
        self.piscar()
        self.acordar()
        t = tk.Toplevel(self.root)
        t.title(titulo)
        t.attributes("-topmost", True)
        t.config(bg=cor, padx=5, pady=5)                     # moldura colorida
        dentro = tk.Frame(t, bg="white")
        dentro.pack(fill="both", expand=True)
        tk.Label(dentro, text=titulo, bg=cor, fg="white", font=("Arial", 14, "bold"), pady=5,
                 wraplength=420).pack(fill="x")
        linhas = self.limpar_texto(corpo)
        for k, l in enumerate(linhas[:9]):
            baixo = l.lower()
            if k == 0:                                         # quem + grupo: bem grande
                tk.Label(dentro, text=l, bg="white", fg=cor, font=("Arial", 14, "bold"), justify="left",
                         anchor="w", wraplength=420, padx=12, pady=5).pack(fill="x")
            elif baixo.startswith(("eu:", "ela:", "voce:", "assunto")):   # conversa de antes: menor e cinza
                tk.Label(dentro, text=l, bg="white", fg="#777", font=("Arial", 11), justify="left", anchor="w",
                         wraplength=420, padx=12, pady=1).pack(fill="x")
            else:                                              # a mensagem de agora: grande e escura
                tk.Label(dentro, text=l, bg="white", fg="#111", font=("Arial", 13), justify="left", anchor="w",
                         wraplength=420, padx=12, pady=2).pack(fill="x")
        tk.Frame(dentro, bg="#dddddd", height=2).pack(fill="x", padx=10, pady=(4, 3))
        try:
            for linha in (msg.buttons or []):
                fr = tk.Frame(dentro, bg="white")
                fr.pack(fill="x", padx=8, pady=2)
                for b in linha:
                    if not getattr(b, "data", None):
                        continue
                    txt = b.text or ""
                    if so_estes and not any(s_ in txt for s_ in so_estes):
                        continue
                    bonito = "".join(c for c in txt if ord(c) < 0x2190 or c.isalnum()).strip() or txt
                    tk.Button(fr, text=bonito, font=("Arial", 12, "bold"), bg=self.cor_botao(txt), fg="white",
                              activebackground=self.cor_botao(txt), activeforeground="white", relief="flat", pady=5,
                              command=lambda x=txt: self.clicar_botao(msg, x, t)).pack(
                        side="left", expand=True, fill="x", padx=4)
        except Exception as e:
            log("erro botoes: %r" % (e,))
        if titulo == "RESPONDER NO GRUPO" and msg is not None:      # lugar pra escrever a resposta do seu jeito
            tk.Label(dentro, text="Ou escreva a sua resposta:", bg="white", fg="#555", font=("Arial", 11),
                     anchor="w").pack(fill="x", padx=12, pady=(6, 0))
            caixa_ = tk.Entry(dentro, font=("Arial", 13), relief="solid", bd=1)
            caixa_.pack(fill="x", padx=12, pady=(2, 4), ipady=4)

            def mandar_minha():
                txt_ = caixa_.get().strip()
                if not txt_:
                    return
                try:
                    if loop_tg[0] is None or cliente is None:
                        return
                    asyncio.run_coroutine_threadsafe(
                        cliente.send_message(msg.chat_id, txt_, reply_to=msg.id), loop_tg[0])
                    log("resposta escrita no cartao do grupo")
                except Exception as e_:
                    log("erro resposta escrita: %r" % (e_,))
                    return
                t.destroy()
            tk.Button(dentro, text="ENVIAR MINHA RESPOSTA", font=("Arial", 12, "bold"), bg="#2e7d32", fg="white",
                      activebackground="#2e7d32", activeforeground="white", relief="flat", pady=5,
                      command=mandar_minha).pack(fill="x", padx=12, pady=(0, 4))
            caixa_.bind("<Return>", lambda e_: mandar_minha())
            t.after(300, caixa_.focus_force)
        tk.Button(dentro, text="FECHAR (so olhei)", font=("Arial", 10), bg="#eeeeee", relief="flat", pady=2,
                  command=t.destroy).pack(pady=(3, 6))
        self.posicionar(t, desloc, largura=450)
        return t

    def quadro_pv_de_novo(self, nome, chave, desloc=0):
        """Cliente chamou de novo sem resposta: oferece parar de avisar (ex.: estao no sexting)."""
        cor = "#ef6c00"
        self.piscar()
        self.acordar()
        t = tk.Toplevel(self.root)
        t.title("Cliente chamou de novo")
        t.attributes("-topmost", True)
        t.config(bg=cor, padx=4, pady=4)
        dentro = tk.Frame(t, bg=self.FUNDO)
        dentro.pack(fill="both", expand=True)
        tk.Label(dentro, text="%s chamou de novo" % nome, bg=cor, fg="white", font=("Arial", 17, "bold"),
                 pady=9, wraplength=460).pack(fill="x")
        tk.Label(dentro, text="Se vocês estão no meio da conversa (sexting, por exemplo), "
                 "dá pra parar de ser avisada desse cliente.", bg=self.FUNDO, fg="#222", font=("Arial", 14),
                 justify="left", wraplength=450, padx=16, pady=12).pack(fill="x")

        def parar_aviso():
            ignorar(chave, nome)
            self.atualizar(True)
            t.destroy()
        tk.Button(dentro, text="NÃO AVISAR MAIS ESSE CLIENTE", font=("Arial", 13, "bold"), bg="#c62828", fg="white",
                  activebackground="#c62828", activeforeground="white", relief="flat", pady=6,
                  command=parar_aviso).pack(fill="x", padx=15, pady=3)
        tk.Button(dentro, text="CONTINUAR AVISANDO", font=("Arial", 12, "bold"), bg="#757575", fg="white",
                  activebackground="#757575", activeforeground="white", relief="flat", pady=5,
                  command=t.destroy).pack(fill="x", padx=15, pady=(3, 12))
        self.posicionar(t, desloc)
        return t

    def checar_quadros(self):
        try:
            if inter.get("novo"):
                inter["novo"] = False
                self.quadro_bot("%s - %s" % (CONTA.upper(), "10 min sem PV"),
                                "Bora interagir? O robo abre 3 grupos pra voce com a resposta pronta.",
                                inter["msg"], self.COR.get(_k, "#d81b60"),
                                so_estes=["Sim", "ocupada", "banco"])
            if not hasattr(self, "quadros_cartao"):
                self.quadros_cartao = {}
            while cartoes_novos:
                c_ = cartoes_novos.pop(0)
                velho = self.quadros_cartao.pop(c_["id"], None)
                if velho is not None:
                    try:
                        velho.destroy()
                    except Exception:
                        pass
                if c_["feito"] or c_["msg"] is None:
                    continue
                corpo = c_["texto"].replace("**", "")
                for q in [q for q in self.quadros_cartao.values() if not q.winfo_exists()]:
                    pass
                self.quadros_cartao = {k: q for k, q in self.quadros_cartao.items() if q.winfo_exists()}
                self.quadros_cartao[c_["id"]] = self.quadro_bot(
                    "RESPONDER NO GRUPO", corpo, c_["msg"], self.COR.get(_k, "#d81b60"),
                    so_estes=["Responder", "Mudar", "Pular", "Encerrar"], desloc=36 * len(self.quadros_cartao))
            while pv_de_novo:
                d_ = pv_de_novo.pop(0)
                self.quadro_pv_de_novo(d_["nome"], d_["chave"], desloc=18 * (len(self.quadros_cartao) + 1))
            if ped.get("novo"):
                ped["novo"] = False
                corpo = "\n".join([l for l in ped["texto"].splitlines() if l.strip()][:6])
                self.quadro_bot("PEDIDO NO GRUPO", corpo, ped["msg"], "#c62828")
        except Exception as e:
            log("erro checar_quadros: %r" % (e,))

    def responder_grupo(self):
        """Caixinha pra responder o grupo que esta esperando (so grupo; PV continua no Telegram)."""
        self.acordar()
        try:
            if not gpend:
                return
            cid = min(gpend, key=lambda k: gpend[k]["t"])
            gp = gpend[cid]
            t = tk.Toplevel(self.root)
            t.title("Responder grupo")
            t.attributes("-topmost", True)
            cor = self.COR.get(_k, "#d81b60")
            tk.Label(t, text="%s - %s" % (CONTA.upper(), gp.get("nome", "grupo")), bg=cor, fg="white",
                     font=("Arial", 13, "bold"), pady=5, wraplength=440).pack(fill="x")
            tk.Label(t, text='%s escreveu:\n"%s"' % (gp.get("quem", "alguem"), gp.get("texto", "") or "(sem texto)"),
                     font=("Arial", 12), justify="left", wraplength=440, padx=12, pady=8).pack(fill="x")
            caixa = tk.Entry(t, font=("Arial", 13))
            for s in random.sample(SUG_RESP, 3):
                tk.Button(t, text=s, font=("Arial", 11), anchor="w",
                          command=lambda s=s: (caixa.delete(0, "end"), caixa.insert(0, s))).pack(fill="x", padx=12, pady=1)
            caixa.pack(fill="x", padx=12, pady=(8, 4))
            aviso = tk.Label(t, text="", font=("Arial", 10), fg="#c62828")
            aviso.pack()

            def enviar():
                txt = caixa.get().strip()
                if not txt:
                    return
                if loop_tg[0] is None or cliente is None:
                    aviso.config(text="Ainda conectando, tente de novo")
                    return
                asyncio.run_coroutine_threadsafe(
                    cliente.send_message(cid, txt, reply_to=gp.get("msg")), loop_tg[0])
                log("respondeu pelo Alerta em %s" % gp.get("nome", cid))
                t.destroy()
            linha = tk.Frame(t)
            linha.pack(fill="x", padx=12, pady=(2, 10))
            tk.Button(linha, text="ENVIAR", font=("Arial", 12, "bold"), bg="#2e7d32", fg="white",
                      command=enviar).pack(side="left", expand=True, fill="x", padx=(0, 3))
            tk.Button(linha, text="FECHAR", font=("Arial", 12, "bold"),
                      command=t.destroy).pack(side="left", expand=True, fill="x", padx=(3, 0))
            caixa.bind("<Return>", lambda e: enviar())
            t.update_idletasks()
            w, h = max(460, t.winfo_reqwidth() or 460), t.winfo_reqheight() or 300
            esq, topo, dir_, baixo = self.area_util()
            t.geometry("%dx%d+%d+%d" % (w, h, esq + self.larg + 14, max(topo, baixo - h - 4)))
            caixa.focus_set()
        except Exception as e:
            log("erro caixa de resposta: %s" % e)

    def area_util(self):
        """Area da tela sem a barra do Windows (esq, topo, dir, baixo); se nao der, usa a tela toda."""
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):
                return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
        return 0, 0, self.sw, self.sh - 48

    def ajustar(self):
        """Janela do tamanho do conteudo, no canto de baixo a esquerda: Vanessinha embaixo, Aninha logo acima."""
        r = self.root
        r.update_idletasks()
        h = r.winfo_reqheight()
        esq, topo, dir_, baixo = self.area_util()
        x = esq + 4
        y = baixo - h - 4 - (0 if _k != "aninha" else 240)
        r.geometry("%dx%d+%d+%d" % (self.larg, h, x, max(topo, y)))
        if not getattr(self, "_logou_pos", False):
            self._logou_pos = True
            log("janela: tela %dx%d, area util %s, tamanho %dx%d, posicao %d,%d" % (
                self.sw, self.sh, (esq, topo, dir_, baixo), self.larg, h, x, max(topo, y)))

    def alternar_mais(self):
        self.mais_vis = not self.mais_vis
        if self.mais_vis:
            self.f_mais.pack(fill="x")
            self.b_mais.config(text="menos  ^")
        else:
            self.f_mais.pack_forget()
            self.b_mais.config(text="mais  v")
        self.ajustar()

    def resumo_do_dia(self):
        """Fim do turno (DESLIGAR): mostra o resumo, salva na pasta relatorios e manda pro Telegram da conta."""
        try:
            if PASTA not in sys.path:
                sys.path.insert(0, PASTA)
            import importlib
            rel = importlib.import_module("relatorio")
            a, b = int(turno_ini[0]), int(time.time())
            ini = datetime.fromtimestamp(a)
            tit = "RESUMO DO SEU DIA - %s (%s a %s)" % ((quem[0] or CONTA).upper(), ini.strftime("%d/%m %H:%M"), time.strftime("%H:%M"))
            txt = rel.montar(a, b, tit, contas=[_k])      # so os dados desta conta (Aninha e Vanessinha nao se misturam)                       # completa (com pausas): so pra Ana
            txt_pessoa = txt                                   # todo mundo ve o mesmo resumo na tela
            # O resumo NAO fica salvo em nenhum lugar do notebook nem nas Mensagens Salvas:
            # vai so pro bot privado da Ana (se estiver configurado) e depois some.
            enviar_bot_resumo(txt)
            t = tk.Toplevel(self.root)
            t.title("Resumo do seu dia")
            t.attributes("-topmost", True)
            cor = self.COR.get(_k, "#d81b60")
            tk.Label(t, text="Resumo do seu dia pra você!", bg=cor, fg="white", font=("Arial", 18, "bold"),
                     pady=6).pack(fill="x")
            CORES_SEC = {"HORAS": "#2e7d32", "SERVIÇOS": "#d81b60", "TELEGRAM PARADO": "#c62828"}
            quadro = tk.Frame(t, bg="white", padx=12, pady=4)
            quadro.pack(fill="both", padx=12, pady=6)
            for ln in txt_pessoa.split("\n")[2:]:
                if not ln.strip():
                    tk.Frame(quadro, height=3, bg="white").pack()
                    continue
                sec = next((c for k, c in CORES_SEC.items() if ln.startswith(k)), None)
                if sec:
                    tk.Label(quadro, text=ln, bg=sec, fg="white", font=("Arial", 14, "bold"),
                             anchor="w", padx=10, pady=2).pack(fill="x", pady=(3, 1))
                    continue
                if ln.strip().startswith("Parado:"):             # destaque grande: tempo com o Telegram parado
                    tk.Label(quadro, text=ln.strip().upper(), bg="#ffebee", fg="#b71c1c", font=("Arial", 22, "bold"),
                             anchor="w", padx=10, pady=4).pack(fill="x", pady=(1, 1))
                    continue
                forte = any(p in ln for p in ("Horas trabalhadas", "Interação nos grupos"))
                tk.Label(quadro, text=ln.strip(), bg="white", fg="#b71c1c" if "Tentar criar" in ln else ("#1b5e20" if forte else "#222222"),
                         font=("Arial", 14, "bold" if forte else "normal"),
                         anchor="w", justify="left", wraplength=940).pack(fill="x", padx=(16 if ln.startswith("    ") else 6, 0))
            tk.Button(t, text="ZERAR CONTADORES E ENCERRAR", font=("Arial", 15, "bold"), bg="#2e7d32", fg="white", pady=6,
                      command=lambda: (zerar(), self.atualizar(True), t.destroy())).pack(fill="x", padx=24, pady=(2, 4))
            tk.Label(t, text="Terminou, até a próxima!  Boas vendas!!!", fg=cor, font=("Arial", 15, "bold")).pack(pady=(0, 8))
            t.protocol("WM_DELETE_WINDOW", lambda: None)        # so fecha apertando o botao
            t.update_idletasks()
            w, h = max(980, t.winfo_reqwidth()), min(t.winfo_reqheight(), self.sh - 50)
            w = min(w, self.sw - 20)
            t.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), 4))
        except Exception as e:
            log("erro no resumo do dia: %s" % e)

    def pausa_clique(self):
        if pausa["ativa"]:
            self.pausa_fim()
        else:
            self.pausa_pergunta()

    def pausa_pergunta(self):
        """Pergunta por que vai pausar (so pra constar no resumo; ninguem e cobrado por isso)."""
        t = tk.Toplevel(self.root)
        t.title("Pausar")
        t.attributes("-topmost", True)
        tk.Label(t, text="Pausar: escreva o motivo", font=("Arial", 16, "bold"), padx=20, pady=12).pack()

        def comecar(motivo):
            iniciar_pausa(motivo)
            t.destroy()
            self.atualizar(True)
        e = tk.Entry(t, font=("Arial", 16), width=34)
        e.pack(fill="x", padx=20, pady=(0, 8))
        e.bind("<Return>", lambda ev: comecar(e.get()))
        tk.Button(t, text="PAUSAR", font=("Arial", 15, "bold"), bg="#fbc02d", pady=6,
                  command=lambda: comecar(e.get())).pack(fill="x", padx=20, pady=(0, 4))
        tk.Button(t, text="Cancelar", font=("Arial", 10), command=t.destroy).pack(pady=(0, 12))
        try:
            e.focus_force()
        except Exception:
            pass
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        t.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), max(0, (self.sh - h) // 2)))

    def lembrar_encerrar(self):
        """Ficou um tempo sem mandar nada e nao esta em pausa: pergunta se terminou o turno (pra ninguem esquecer ligado)."""
        try:
            agora = time.time()
            if agora - getattr(self, "_chk_enc", 0) < 60:
                return
            self._chk_enc = agora
            lim = cfg.get("lembrar_encerrar_min", 30) * 60
            if not lim or not cfg.get("ligado", True) or pausa["ativa"] or getattr(self, "jenc", None) is not None:
                return
            base = max(ultima_atividade(), turno_ini[0], getattr(self, "_enc_ok", 0))
            if agora - base < lim:
                return
            t = self.jenc = tk.Toplevel(self.root)
            t.title("Terminou o turno?")
            t.attributes("-topmost", True)
            t.config(bg="#1565c0", padx=6, pady=6)
            tk.Label(t, text="Terminou o turno?", bg="#1565c0", fg="white", font=("Arial", 22, "bold")).pack(pady=(4, 2))
            tk.Label(t, text="Faz 30 minutos que nada foi enviado.\nSaiu um pouquinho? PAUSE e escreva o motivo.\n"
                     "Terminou? Encerre pra ver o resumo.", bg="#1565c0", fg="white", font=("Arial", 14),
                     justify="center").pack(pady=(0, 8))

            def fechar():
                self.jenc = None
                t.destroy()

            def aqui():
                self._enc_ok = time.time()
                fechar()

            def encerrar():
                fechar()
                self.alternar("ligado")
            def pausar():
                fechar()
                self.pausa_pergunta()
            tk.Button(t, text="PAUSAR (escrever o motivo)", font=("Arial", 16, "bold"), bg="#fbc02d", fg="#222", pady=8,
                      command=pausar).pack(fill="x", padx=10, pady=3)
            tk.Button(t, text="ENCERRAR O TURNO (ver resumo)", font=("Arial", 16, "bold"), bg="#2e7d32", fg="white", pady=8,
                      command=encerrar).pack(fill="x", padx=10, pady=3)
            tk.Button(t, text="Ainda estou trabalhando", font=("Arial", 13, "bold"), bg="#eeeeee", pady=5,
                      command=aqui).pack(fill="x", padx=10, pady=(3, 8))
            t.protocol("WM_DELETE_WINDOW", aqui)
            self.acordar()
            tocar(som_ou(SOM_PLIM, SOM_GRUPO))
            t.update_idletasks()
            w, h = max(440, t.winfo_reqwidth()), t.winfo_reqheight()
            t.geometry("%dx%d+%d+%d" % (w, h, max(0, (self.sw - w) // 2), max(0, (self.sh - h) // 2)))
        except Exception as e:
            log("erro lembrete encerrar: %s" % e)

    def janela_pausa_tick(self):
        """Enquanto estiver em pausa fica uma telinha amarela na tela (por cima de tudo) pra ninguem esquecer de voltar."""
        try:
            jp = getattr(self, "jp", None)
            if jp is not None and not jp.winfo_exists():
                jp = self.jp = None
            if not pausa["ativa"]:
                if jp is not None:
                    jp.destroy()
                    self.jp = None
                return
            minutos = int((time.time() - pausa["ini"]) / 60)
            if jp is None:
                self.acordar()
                jp = self.jp = tk.Toplevel(self.root)
                jp.title("Em pausa")
                jp.attributes("-topmost", True)
                jp.config(bg="#fbc02d", padx=6, pady=6)
                self.jp_titulo = tk.Label(jp, text="EM PAUSA", bg="#fbc02d", fg="#222", font=("Arial", 22, "bold"))
                self.jp_titulo.pack()
                self.jp_motivo = tk.Label(jp, text="", bg="#fbc02d", fg="#222", font=("Arial", 15), wraplength=360)
                self.jp_motivo.pack(pady=(0, 6))
                tk.Button(jp, text="VOLTEI", font=("Arial", 20, "bold"), bg="#2e7d32", fg="white", pady=6,
                          command=lambda: (terminar_pausa(), self.atualizar(True))).pack(fill="x", padx=10, pady=(0, 6))
                jp.update_idletasks()
                w, h = max(400, jp.winfo_reqwidth()), jp.winfo_reqheight()
                y = self.sh // 2 - h - 8 if _k == "aninha" else self.sh // 2 + 8      # Aninha em cima, Vanessinha embaixo
                jp.geometry("%dx%d+%d+%d" % (w, h, max(0, self.sw - w - 20), max(0, y)))
            self.jp_titulo.config(text="%s EM PAUSA - %d min" % (CONTA.upper(), minutos))
            self.jp_motivo.config(text="%s (desde %s)" % (pausa["motivo"], time.strftime("%H:%M", time.localtime(pausa["ini"]))))
            jp.attributes("-topmost", True)
        except Exception as e:
            log("erro janela pausa: %s" % e)

    def pausa_fim(self):
        terminar_pausa()
        self.atualizar(True)

    def _hwnd(self):
        import ctypes
        return ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()

    def minimizada(self):
        try:
            import ctypes
            return bool(ctypes.windll.user32.IsIconic(self._hwnd()))
        except Exception:
            return self.root.state() == "iconic"

    def piscar(self):
        """Piscada SEM som: botao do Alerta na barra de tarefas (se minimizado) e faixa do topo (se aberto)."""
        try:
            agora = time.time()
            if agora - getattr(self, "_ult_pisc", 0) < 4:
                return
            self._ult_pisc = agora
            try:
                import ctypes
                from ctypes import wintypes

                class FLASHWINFO(ctypes.Structure):
                    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                                ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
                info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), self._hwnd(), 3 | 12, 8, 0)    # pisca ate a pessoa abrir
                ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
            except Exception:
                pass
            cor = self.COR.get(_k, "#d81b60")

            def pisca(n):
                try:
                    self.cab.config(bg="#fff176" if n % 2 else cor, fg="#222" if n % 2 else "white")
                    if n > 0:
                        self.root.after(250, lambda: pisca(n - 1))
                    else:
                        self.cab.config(bg=cor, fg="white")
                except Exception:
                    pass
            pisca(9)
        except Exception:
            pass

    def acordar(self):
        """Janela minimizada abre sozinha quando tem servico (PV, pedido, grupo, cartao).
        No Windows abre SEM tirar o foco do que voce esta fazendo (ex.: chamada, OBS)."""
        try:
            if self.minimizada() and not cfg.get("modo_minimizado", False):
                self.piscar()                      # a pessoa minimizou: so pisca (sem som), ela abre quando quiser
                return
            if self.minimizada():
                try:
                    import ctypes
                    ctypes.windll.user32.ShowWindow(self._hwnd(), 4)      # SW_SHOWNOACTIVATE: mostra sem ativar
                except Exception:
                    self.root.deiconify()
                if self.minimizada():
                    self.root.deiconify()                                 # garantia (se o jeito sem foco falhou)
            self.root.attributes("-topmost", True)
        except Exception:
            pass

    def alternar_min(self):
        cfg["modo_minimizado"] = not cfg.get("modo_minimizado", False)
        salvar()
        self._livre_desde = time.time()
        if not cfg["modo_minimizado"]:
            self.acordar()
        self.atualizar(True)

    def alternar(self, chave):
        cfg[chave] = not cfg.get(chave, True)
        if chave == "ligado" and cfg[chave]:
            turno_ini[0] = time.time()                  # LIGAR = comeco de um turno novo
            self.root.after(300, self.perguntar_quem)   # e pergunta de novo quem esta trabalhando
        if chave == "ligado" and not cfg[chave]:
            terminar_pausa()
            aviso_desligou(quem[0], turno_ini[0])
            self.resumo_do_dia()
            pendentes.clear()
            lidos.clear()
            gpend.clear()
            inter_atividade()
            parar_som()
        salvar()
        self.atualizar(True)

    def alternar_post(self):
        global post_prox, post_pend
        cfg["postagens_van"] = not cfg.get("postagens_van", False)
        post_prox = 0.0
        post_pend = False
        if not cfg["postagens_van"]:
            parar_som()
        salvar()
        self.atualizar(True)

    def fiz_post(self):
        global post_prox, post_pend
        post_pend = False
        post_prox = time.time() + POST_INTERVALO
        parar_som()
        log("FIZ: postagens; proximo lembrete em 1h20")
        self.atualizar(True)

    def parar(self):
        pendentes.clear()
        lidos.clear()
        parar_som()
        log("som parado pelo botao")

    def linha(self, pai, texto, rotulo, cor, comando):
        f = tk.Frame(pai)
        f.pack(fill="x", pady=1)
        tk.Label(f, text=texto, anchor="w", font=("Arial", 9)).pack(side="left", fill="x", expand=True)
        tk.Button(f, text=rotulo, bg=cor, fg="white", font=("Arial", 8, "bold"),
                  command=comando).pack(side="right")

    def info_faixa(self):
        """Uma linha por assunto. Laranja no comeco; vermelha se esperar 5 min ou mais, ou se tiver PV."""
        linhas, urgente = [], False
        agora = time.time()
        if gpend:
            n = len(gpend)
            velho = int((agora - min(g["t"] for g in gpend.values())) / 60)
            linhas.append("%d grupo%s esperando - o mais antigo ha %d min" % (n, "s" if n > 1 else "", velho))
            if velho >= 5:
                urgente = True
        if pendentes and cfg.get("avisar_pv", True):
            velho_pv = min(pendentes, key=pendentes.get)
            nome_pv = pv_info.get(velho_pv, {}).get("nome", "")
            linhas.append("PV: %d esperando voce%s" % (len(pendentes), (" (" + nome_pv + ")") if nome_pv else ""))
            urgente = True
        if inter["texto"]:
            linhas.append(inter["texto"])
        if linhas and pendentes:
            linhas.append("(clique aqui para abrir o PV no Telegram)")
        elif linhas and gpend:
            linhas.append("(clique aqui para responder)")
        return linhas, urgente

    def atualizar(self, forcar=False):
        on = cfg.get("ligado", True)
        self.b_mestre.config(text="DESLIGAR" if on else "LIGAR", bg=self.VERDE if on else self.CINZA)
        self.b_pv.config(text="PV: ON" if cfg.get("avisar_pv", True) else "PV: OFF",
                         bg=self.VERDE if cfg.get("avisar_pv", True) else self.CINZA)
        self.b_gr.config(text="GRUPOS: ON" if cfg.get("avisar_grupos", True) else "GRUPOS: OFF",
                         bg=self.VERDE if cfg.get("avisar_grupos", True) else self.CINZA)
        self.b_mudo.config(text="VOZ SILENCIADA (avisos só na tela)" if cfg.get("mudo", False) else "SILENCIAR VOZ",
                           bg="#6a1b9a" if cfg.get("mudo", False) else "#455a64")
        if pausa["ativa"] and time.time() - pausa.get("lembrou", pausa["ini"]) > cfg.get("pausa_lembrar_min", 20) * 60:
            pausa["lembrou"] = time.time()          # nao deixa esquecer de voltar
            tocar(som_ou(SOM_PLIM, SOM_GRUPO))
        self.janela_pausa_tick()
        self.lembrar_encerrar()
        if pausa["ativa"]:
            self.b_pausa.config(text="VOLTEI (sair da pausa)", bg="#2e7d32", fg="white")
            self.l_pausa.config(text="EM PAUSA: %s (desde %s)" % (pausa["motivo"], time.strftime("%H:%M", time.localtime(pausa["ini"]))))
            self.l_pausa.pack(fill="x", before=self.b_mais)
        else:
            self.b_pausa.config(text="PAUSAR (preciso sair)", bg="#fbc02d", fg="#222")
            self.l_pausa.pack_forget()
        self.b_min.config(text="JANELA: MINIMIZA SOZINHA" if cfg.get("modo_minimizado", False) else "JANELA: SEMPRE VISIVEL",
                          bg="#00695c" if cfg.get("modo_minimizado", False) else "#455a64")
        self.b_som.config(text="SOM: SUAVE" if cfg.get("som_suave") else "SOM: FORTE",
                          bg="#6a1b9a" if cfg.get("som_suave") else "#c62828")
        if cfg.get("postagens_van", False):
            if post_pend:
                txt_p, cor_p = "POSTAGENS: HORA DE POSTAR!", self.VERM
            else:
                falta = max(0, int((post_prox - time.time()) / 60)) if post_prox else 80
                txt_p, cor_p = "POSTAGENS: ON (proximo em %d min)" % falta, self.VERDE
        else:
            txt_p, cor_p = "POSTAGENS: OFF", self.CINZA
        self.b_post.config(text=txt_p, bg=cor_p)

        self.contador.config(text="Interação nos grupos %d   |   Disponível %d" % (cont["conversas"], cont["on"]))
        self.l_parada.config(text="Conta parada esta noite: %s (10 min sem mandar nada)" % parado_texto())
        self.checar_quadros()

        # faixa (so aparece quando tem alguem esperando)
        linhas, urgente = self.info_faixa() if on else ([], False)
        tf = "\n".join(linhas)
        if tf:
            self._pisca = not getattr(self, "_pisca", False)
            if urgente:                         # vermelho piscando (alterna com branco)
                cor_f, fg_f = (self.VERM, "white") if self._pisca else ("white", self.VERM)
            else:
                cor_f, fg_f = "#f9a825", "#222"
            mudou = (tf != self.faixa.cget("text")) or (urgente != getattr(self, "_urg_ant", None))
            self._urg_ant = urgente
            self.faixa.config(text=tf, bg=cor_f, fg=fg_f)
            if not self.faixa_vis:
                self.faixa.pack(fill="x", padx=6, pady=(4, 0), before=self.contador)
                self.faixa_vis = True
                mudou = True
            if mudou:
                self.ajustar()
        elif self.faixa_vis:
            self.faixa.pack_forget()
            self.faixa_vis = False
            self.ajustar()
        if not on:
            self.status.config(text="Alerta desligado")
            self.status.pack(fill="x", before=self.b_mais)
        else:
            self.status.pack_forget()

        ign = list(cfg.get("ignorar", []))
        sig = (tuple(r["chave"] + r["hora"] for r in recentes), tuple(ign))
        if forcar or sig != self.sig:
            self.sig = sig
            for fr in (self.f_rec, self.f_ign):
                for w in fr.winfo_children():
                    w.destroy()
            ign_s = {str(x) for x in ign}
            mostrou = False
            for r in list(recentes):
                if r["chave"] in ign_s:
                    continue
                mostrou = True
                self.linha(self.f_rec, "%s - %s (%s)" % (r["tipo"], r["nome"], r["hora"]),
                           "IGNORAR", self.VERM,
                           lambda c=r["chave"], n=r["nome"]: self.ignorar_e_atualizar(c, n))
            if not mostrou:
                tk.Label(self.f_rec, text="(ninguem esperando)", fg="#777").pack(anchor="w")
            if not ign:
                tk.Label(self.f_ign, text="(ninguem ignorado)", fg="#777").pack(anchor="w")
            for chave in ign:
                nome = cfg.get("ignorar_nomes", {}).get(chave, chave)
                self.linha(self.f_ign, nome, "VOLTAR", self.VERDE, lambda c=chave: self.voltar_e_atualizar(c))
            if self.mais_vis:
                self.ajustar()

        # janela minimizada: abre quando tem servico, volta a minimizar sozinha depois de ~40 s livre
        if cfg.get("modo_minimizado", False) and on:
            try:
                abertas = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel) and w.winfo_exists()]
                ocupado = bool(pendentes or gpend or self.faixa_vis or abertas or ped.get("novo") or inter.get("novo") or cartoes_novos or pv_de_novo)
            except Exception:
                ocupado = True
            if ocupado:
                self._livre_desde = time.time()
                self.acordar()
            elif time.time() - getattr(self, "_livre_desde", time.time()) > 40 and not self.minimizada():
                try:
                    self.root.iconify()
                except Exception:
                    pass
        # garante que a janela continua por cima (sem roubar o foco)
        if time.time() - self.ultimo_topo > 20 and not self.minimizada():
            self.ultimo_topo = time.time()
            try:
                self.root.attributes("-topmost", True)
                self.root.lift()
            except Exception:
                pass
        self.root.after(1000, self.atualizar)

    def ignorar_e_atualizar(self, chave, nome):
        ignorar(chave, nome)
        self.atualizar(True)

    def voltar_e_atualizar(self, chave):
        designorar(chave)
        self.atualizar(True)


if __name__ == "__main__":
    so_uma_vez()
    aviso_turno_anterior()
    threading.Thread(target=thread_telegram, daemon=True).start()
    Painel().root.mainloop()
