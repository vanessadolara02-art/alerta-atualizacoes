# Atualiza o Alerta sozinho: confere no GitHub se tem versao nova e baixa. Roda antes de abrir os alertas.
# Le a lista "arquivos.txt" do GitHub (uma linha por arquivo; sons ficam como sons/nome.wav).
# Nao mexe em configuracoes, sessoes nem contadores.
import os, sys, time, shutil, py_compile, json, urllib.request

PASTA = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("ALERTA_BASE", "https://raw.githubusercontent.com/vanessadolara02-art/alerta-atualizacoes/main/")
PADRAO = ["alerta_notebook.py", "relatorio.py", "vigia.py", "horarios.json", "atualizar.py"]
VERSAO_LOCAL = os.path.join(PASTA, "versao_instalada.txt")
NOVO_SELF = os.path.join(PASTA, "atualizar.py.novo")


def baixar(nome):
    req = urllib.request.Request(BASE + nome + "?t=%d" % time.time(), headers={"Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=20).read()


def lista():
    try:
        txt = baixar("arquivos.txt").decode("utf-8", "ignore")
        itens = [l.strip() for l in txt.splitlines() if l.strip() and not l.strip().startswith("#")]
        itens = [i for i in itens if ".." not in i and not i.startswith(("/", "\\")) and ":" not in i]
        return itens or PADRAO
    except Exception:
        return PADRAO


def main():
    # troca o proprio atualizador, se a rodada anterior deixou um novo pronto
    if os.path.exists(NOVO_SELF):
        try:
            os.replace(NOVO_SELF, os.path.join(PASTA, "atualizar.py"))
        except Exception:
            pass
    try:
        nova = baixar("versao.txt").decode("utf-8", "ignore").strip()
    except Exception:
        return                      # sem internet ou repositorio fora: abre a versao que ja tem
    try:
        atual = open(VERSAO_LOCAL, encoding="utf-8").read().strip()
    except Exception:
        atual = ""
    if not nova or nova == atual:
        return
    print("Atualizando o Alerta (versao %s)..." % nova)
    tmp = os.path.join(PASTA, "_atualizando")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        itens = lista()
        baixados = []
        for n in itens:
            try:
                dados = baixar(n)
                destino = os.path.join(tmp, n.replace("/", os.sep))
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                if n.lower().endswith((".py", ".json", ".ps1", ".bat", ".txt")):
                    if len(dados) < 20:
                        raise ValueError("arquivo %s veio vazio" % n)
                    if n.endswith(".py") and len(dados) < 500:
                        raise ValueError("arquivo %s veio vazio" % n)
                with open(destino, "wb") as f:
                    f.write(dados)
                if n.endswith(".py"):
                    py_compile.compile(destino, doraise=True)   # so troca se o programa novo estiver inteiro
                elif n.endswith(".json"):
                    json.loads(dados.decode("utf-8"))
                baixados.append(n)
            except Exception as e:
                # os 4 principais sao obrigatorios; sons e extras que falham sao so pulados
                if n in PADRAO:
                    raise
                print("Pulei %s (%s)" % (n, e))
        os.makedirs(os.path.join(PASTA, "velhos"), exist_ok=True)
        for n in baixados:
            origem = os.path.join(tmp, n.replace("/", os.sep))
            if n == "atualizar.py":
                shutil.copy2(origem, NOVO_SELF)   # entra na proxima abertura
                continue
            destino = os.path.join(PASTA, n.replace("/", os.sep))
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            if os.path.exists(destino) and n.endswith((".py", ".json")):
                shutil.copy2(destino, os.path.join(PASTA, "velhos", os.path.basename(n) + ".anterior"))
            shutil.copy2(origem, destino)
        with open(VERSAO_LOCAL, "w", encoding="utf-8") as f:
            f.write(nova)
        print("Pronto: Alerta atualizado.")
    except Exception as e:
        print("Nao consegui atualizar agora (%s). Abrindo a versao atual." % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
