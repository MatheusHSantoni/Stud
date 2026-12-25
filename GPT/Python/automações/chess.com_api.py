#!/usr/bin/env python3
"""Baixa todos os PGNs disponíveis no histórico público do Chess.com.

Uso: python chesscom_baixar_tudo.py
     python chesscom_baixar_tudo.py --usuario pxmath
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API = "https://api.chess.com/pub/player"
MAX_TENTATIVAS = 5
ERROS_TEMPORARIOS = {429, 500, 502, 503, 504}
PADRAO_MES = re.compile(r"/games/(\d{4})/(0[1-9]|1[0-2])/?$")
PADRAO_PGN = re.compile(r'^\[Event\s+"', re.MULTILINE)


def requisitar_json(url, usuario, aceitar_ausente=False):
    headers = {
        "User-Agent": f"ChessArchivePersonalBackup/3.0 (usuario: {usuario})",
        "Accept": "application/json",
    }
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        try:
            with urlopen(Request(url, headers=headers), timeout=40) as resposta:
                dados = json.load(resposta)
            if not isinstance(dados, dict):
                raise ValueError(f"Resposta JSON inesperada: {url}")
            return dados
        except HTTPError as erro:
            if aceitar_ausente and erro.code in {404, 410}:
                return None
            if erro.code not in ERROS_TEMPORARIOS or tentativa == MAX_TENTATIVAS:
                raise RuntimeError(f"HTTP {erro.code} em {url}") from erro
            retry = erro.headers.get("Retry-After") if erro.headers else None
            espera = min(int(retry), 60) if retry and retry.isdigit() else min(2 ** (tentativa - 1), 20)
        except (URLError, TimeoutError, ConnectionError) as erro:
            if tentativa == MAX_TENTATIVAS:
                raise RuntimeError(f"Falha de conexão em {url}: {erro}") from erro
            espera = min(2 ** (tentativa - 1), 20)
        except (json.JSONDecodeError, UnicodeDecodeError) as erro:
            raise RuntimeError(f"JSON inválido em {url}: {erro}") from erro
        print(f"  Nova tentativa em {espera}s ({tentativa}/{MAX_TENTATIVAS})...", flush=True)
        time.sleep(espera)
    raise RuntimeError("Falha inesperada de rede")


def periodos_disponiveis(usuario):
    dados = requisitar_json(f"{API}/{usuario}/games/archives", usuario)
    urls = dados.get("archives")
    if not isinstance(urls, list):
        raise ValueError("A API não retornou a lista de meses ('archives').")
    periodos = set()
    for url in urls:
        if not isinstance(url, str):
            raise ValueError("A API retornou um endereço de arquivo inválido.")
        achou = PADRAO_MES.search(url)
        if not achou:
            raise ValueError(f"Formato de arquivo mensal inesperado: {url}")
        periodos.add(f"{achou.group(1)}-{achou.group(2)}")
    return sorted(periodos)


def partidas_do_mes(usuario, periodo):
    ano, mes = periodo.split("-")
    dados = requisitar_json(f"{API}/{usuario}/games/{ano}/{mes}", usuario, aceitar_ausente=True)
    if dados is None:
        return [], 0
    jogos = dados.get("games")
    if not isinstance(jogos, list):
        raise ValueError(f"{periodo}: resposta sem lista de partidas ('games').")
    partidas, vistos = [], set()
    sem_pgn = 0
    for jogo in jogos:
        pgn = jogo.get("pgn") if isinstance(jogo, dict) else None
        if not isinstance(pgn, str):
            sem_pgn += 1
            continue
        pgn = pgn.lstrip("\ufeff\n\r \t").strip()
        if not PADRAO_PGN.match(pgn):
            sem_pgn += 1
            continue
        url = jogo.get("url")
        identificador = url.strip() if isinstance(url, str) and url.strip() else pgn
        if identificador not in vistos:
            vistos.add(identificador)
            partidas.append((identificador, pgn))
    return partidas, sem_pgn


def gravar_arquivo_atomico(caminho, conteudo):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=caminho.parent, delete=False) as arquivo:
            temporario = Path(arquivo.name)
            arquivo.write(conteudo)
        temporario.replace(caminho)
    finally:
        if temporario is not None:
            temporario.unlink(missing_ok=True)


def principal():
    parser = argparse.ArgumentParser(description="Baixa todo o histórico de partidas do Chess.com.")
    parser.add_argument("--usuario", default="pxmath", help="Usuário do Chess.com (padrão: pxmath)")
    parser.add_argument("--saida", default=None, help="Caminho opcional do PGN consolidado")
    args = parser.parse_args()
    usuario = args.usuario.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", usuario):
        parser.error("Usuário inválido.")

    pasta = Path(f"{usuario}_historico_mensal")
    saida = Path(args.saida) if args.saida else Path(f"{usuario}_partidas_completo.pgn")
    parcial = saida.with_name(saida.stem + "_parcial" + saida.suffix)
    print(f"Buscando todo o histórico de {usuario}...", flush=True)
    periodos = periodos_disponiveis(usuario)
    if not periodos:
        print("Nenhum mês disponível. Arquivos anteriores preservados.")
        return 0

    print(f"{len(periodos)} meses listados: {periodos[0]} a {periodos[-1]}.")
    if any(saida.resolve() == (pasta / f"{usuario}_{p}.pgn").resolve() or parcial.resolve() == (pasta / f"{usuario}_{p}.pgn").resolve() for p in periodos):
        parser.error("O arquivo consolidado não pode ter o mesmo caminho de um arquivo mensal.")
    todos, vistos, falhas, ignorados = [], set(), [], []
    ausentes = meses_salvos = 0
    for indice, periodo in enumerate(periodos, 1):
        print(f"[{indice}/{len(periodos)}] {periodo}...", flush=True)
        try:
            partidas, sem_pgn = partidas_do_mes(usuario, periodo)
            ausentes += sem_pgn
            if not partidas:
                ignorados.append(periodo)
                print(f"  Ignorado: nenhum PGN disponível ({sem_pgn} entradas sem PGN).")
                continue
            caminho = pasta / f"{usuario}_{periodo}.pgn"
            gravar_arquivo_atomico(caminho, "\n\n".join(pgn for _, pgn in partidas) + "\n")
            meses_salvos += 1
            for identificador, pgn in partidas:
                if identificador not in vistos:
                    vistos.add(identificador)
                    todos.append(pgn)
            print(f"  {len(partidas)} partidas salvas." + (f" ({sem_pgn} entradas sem PGN)" if sem_pgn else ""))
        except (RuntimeError, ValueError, OSError) as erro:
            falhas.append(periodo)
            print(f"  Falha: {erro}. Continuando com os demais meses.", flush=True)
        finally:
            if indice < len(periodos):
                time.sleep(0.5)

    print(f"\nTotal: {len(todos)} partidas únicas; {meses_salvos} meses salvos; {len(ignorados)} meses ignorados; {len(falhas)} meses com falha.")
    if ignorados:
        print("Meses sem PGN disponíveis: " + ", ".join(ignorados))
    if ausentes:
        print(f"Aviso: {ausentes} entradas sem PGN utilizável.")
    if falhas:
        print("Meses com falha real: " + ", ".join(falhas))
        if todos:
            gravar_arquivo_atomico(parcial, "\n\n".join(todos) + "\n")
            print(f"Download parcial salvo em: {parcial.resolve()}")
        print("O consolidado completo anterior foi preservado. Execute novamente para tentar recuperar os meses com falha.")
        return 1
    if not todos:
        print("Nenhum PGN disponível. Arquivos anteriores preservados.")
        return 0
    gravar_arquivo_atomico(saida, "\n\n".join(todos) + "\n")
    print(f"Arquivo completo para enviar: {saida.resolve()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(principal())
    except (RuntimeError, ValueError, OSError) as erro:
        sys.exit(f"Erro: {erro}")
