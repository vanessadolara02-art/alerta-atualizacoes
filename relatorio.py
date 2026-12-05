# Relatorio de trabalho da ajudante (junta Aninha + Vanessinha).
# Uso: python relatorio.py [hora_inicio] [hora_fim]   (padrao: 7 15)  |  python relatorio.py 7 15 2026-12-04
import os, sys, time
from datetime import datetime, timedelta

PASTA = os.path.dirname(os.path.abspath(__file__))
CONTAS = [("Aninha", "eventos.log"), ("Vanessinha", "eventos_vanessinha.log")]
GAP = 300      # cada mensagem conta como 5 min de atividade (conversa emendada = sem buraco)


def ler(arq):
    r = []
    try:
        with open(os.path.join(PASTA, arq), encoding="utf-8") as f:
            for l in f:
                p = l.split()
                if len(p) == 2 and p[0].isdigit():
                    k, _, chat = p[1].partition("@")
                    r.append((int(p[0]), k, chat))
    except Exception:
        pass
    return r


def uniao(tempos, a, b):
    """Segundos cobertos por intervalos [t, t+GAP] dentro da janela [a, b]."""
    tot, fim = 0, a
    for t in sorted(tempos):
        i, f = max(t, a, fim), min(t + GAP, b)
        if f > i:
            tot += f - i
            fim = f
    return tot


def mm(seg):
    m = int(round(seg / 60.0))
    return "%dh%02d" % (m // 60, m % 60) if m >= 60 else "%d min" % m


def pct(a, b):
    if not b:
        return "0%"
    v = 100.0 * a / b
    if 0 < v < 1:
        return "menos de 1%"
    return "%d%%" % min(100, round(v))


def montar(a, b, titulo, completo=True, contas=None):
    """Texto do relatorio entre os instantes a e b (segundos). Soma Aninha + Vanessinha."""
    jan = max(1, b - a)
    por, todos = {}, []
    for nome, arq in CONTAS:
        if contas and nome.lower() not in [c.lower() for c in contas]:
            continue
        ev = [(t, k, c) for t, k, c in ler(arq) if a <= t <= b]
        por[nome] = ev
        todos += ev
    def n(ev, k): return sum(1 for _, x, _c in ev if x == k)
    def tt(ev, ks): return [t for t, x, _c in ev if x in ks]

    JAN_ON = 600     # um pedido conta como atendido se ela (qualquer conta) mandou "on" no mesmo grupo em ate 10 min
    ons = {}
    for t, x, c in todos:
        if x == "on":
            ons.setdefault(c, []).append(t)

    def atendido(t, c):
        return any(t - 60 <= o <= t + JAN_ON for o in ons.get(c, []))

    def conta_atend(ev):
        ps = [(t, c) for t, x, c in ev if x == "pedido"]
        return sum(1 for t, c in ps if atendido(t, c)), len(ps)

    def pausas_de(ev):
        r, aberta = [], None
        for t, x, c in ev:
            if x == "pausa_ini":
                aberta = (t, c.replace("_", " "))
            elif x == "pausa_fim" and aberta:
                r.append((aberta[0], t, aberta[1]))
                aberta = None
        if aberta:
            r.append((aberta[0], b, aberta[1]))
        return r

    L = [titulo, "", ""]
    tot_g, tot_ch = 0, 0
    linhas_srv = []
    for nome in por:
        e = por[nome]
        ok, ped = conta_atend(e)
        tot_g += n(e, "grupo")
        tot_ch += n(e, "mencao") + n(e, "cartao")
        linhas_srv.append("  %s: estimativa %d, você respondeu %d (%s)" % (nome, ped, ok, pct(ok, ped)))
    pausas = []
    for nome in por:
        pausas += pausas_de(por[nome])
    pausas.sort()
    uni = []
    for ini_, fim_, _m in pausas:
        ini_, fim_ = max(ini_, a), min(fim_, b)
        if fim_ <= ini_:
            continue
        if uni and ini_ <= uni[-1][1]:
            uni[-1][1] = max(uni[-1][1], fim_)
        else:
            uni.append([ini_, fim_])
    seg_pausa = sum(f - i_ for i_, f in uni)
    trechos, cur = [], a
    for i_, f in uni:
        if i_ > cur:
            trechos.append((cur, i_))
        cur = max(cur, f)
    if cur < b:
        trechos.append((cur, b))
    ativ = sorted(tt(todos, ("pv", "grupo", "on")))
    BURACO = 1200
    parado_seg = 0
    for ti, tf in trechos:
        pts = [ti] + [t for t in ativ if ti <= t <= tf] + [tf]
        for p, q in zip(pts, pts[1:]):
            if q - p >= BURACO:
                parado_seg += q - p
    trabalhado = max(0, (b - a) - seg_pausa - parado_seg)

    pv = uniao(tt(todos, ("pv",)), a, b)
    gr = uniao(tt(todos, ("grupo", "on")), a, b)
    L.append("HORAS")
    L.append("  Entrada: %s     Saída: %s" % (time.strftime("%H:%M", time.localtime(a)), time.strftime("%H:%M", time.localtime(b))))
    if pausas:
        L.append("  Pausas: %s" % mm(seg_pausa))
        for ini_, fim_, mot in pausas:
            L.append("    %s - %s (%s) %s" % (time.strftime("%H:%M", time.localtime(ini_)),
                                              time.strftime("%H:%M", time.localtime(fim_)), mm(fim_ - ini_), mot))
    else:
        L.append("  Pausas: nenhuma")
    L.append("  Horas trabalhadas: %s" % mm(trabalhado))
    L.append("")
    L.append("SERVIÇOS NOS GRUPOS")
    L += linhas_srv
    L.append("  Interação nos grupos: %d (%s do que o bot sugeriu)" % (tot_g, pct(tot_g, tot_ch)))
    L.append("")
    L.append("TELEGRAM PARADO (sem tentar criar oportunidades)")
    L.append("  Parado: %s" % mm(parado_seg))
    if parado_seg >= 1200:
        L.append("  Tentar criar oportunidades é sempre uma chance de venda.")
    return "\n".join(L)


def main():
    args = [x for x in sys.argv[1:]]
    hi = int(args[0]) if len(args) > 0 else 7
    hf = int(args[1]) if len(args) > 1 else 15
    agora = datetime.now()
    if len(args) > 2:
        dia = datetime.strptime(args[2], "%Y-%m-%d")
    else:
        dia = agora.replace(hour=0, minute=0, second=0, microsecond=0)
        if agora.hour < hi:
            dia -= timedelta(days=1)
    ini = dia.replace(hour=hi)
    fim = dia.replace(hour=hf) if hf > hi else dia.replace(hour=hf) + timedelta(days=1)
    a, b = int(ini.timestamp()), int(min(fim, agora).timestamp())
    if b <= a:
        print("Ainda nao comecou esse horario.")
        return
    titulo = "RELATORIO DE TRABALHO - %s, das %02dh as %02dh%s" % (
        ini.strftime("%d/%m/%Y"), hi, hf, "" if fim <= agora else " (ate agora %s)" % agora.strftime("%H:%M"))
    txt = montar(a, b, titulo)
    print(txt)
    salvar(txt, dia.strftime("%Y-%m-%d"))


def salvar(txt, nome):
    try:
        pst = os.path.join(PASTA, "relatorios")
        os.makedirs(pst, exist_ok=True)
        with open(os.path.join(pst, "relatorio_%s.txt" % nome), "w", encoding="utf-8") as f:
            f.write(txt + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    main()
