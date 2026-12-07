# Atualiza o Alerta sozinho: confere no GitHub se tem versao nova e baixa. Roda antes de abrir os alertas.
# Nao mexe em configuracoes, sessoes, sons nem contadores: so nos programas.
import os, sys, time, shutil, py_compile, json, urllib.request

PASTA = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("ALERTA_BASE", "https://raw.githubusercontent.com/vanessadolara02-art/alerta-atualizacoes/main/")
ARQS = ["alerta_notebook.py", "relatorio.py", "vigia.py", "horarios.json"]
VERSAO_LOCAL = os.path.join(PASTA, "versao_instalada.txt")


def baixar(nome):
    req = urllib.request.Request(BASE + nome + "?t=%d" % time.time(), headers={"Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=10).read()


def main():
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
        for n in ARQS:
            dados = baixar(n)
            if len(dados) < (20 if n.endswith(".json") else 2000):
                raise ValueError("arquivo %s veio vazio" % n)
            destino = os.path.join(tmp, n)
            with open(destino, "wb") as f:
                f.write(dados)
            if n.endswith(".py"):
                py_compile.compile(destino, doraise=True)   # so troca se o programa novo estiver inteiro
            else:
                json.loads(dados.decode("utf-8"))            # horarios.json tem que ser um JSON valido
        os.makedirs(os.path.join(PASTA, "velhos"), exist_ok=True)
        for n in ARQS:
            atualf = os.path.join(PASTA, n)
            if os.path.exists(atualf):
                shutil.copy2(atualf, os.path.join(PASTA, "velhos", n + ".anterior"))
            shutil.copy2(os.path.join(tmp, n), atualf)
        with open(VERSAO_LOCAL, "w", encoding="utf-8") as f:
            f.write(nova)
        print("Pronto: Alerta atualizado.")
    except Exception as e:
        print("Nao consegui atualizar agora (%s). Abrindo a versao atual." % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
