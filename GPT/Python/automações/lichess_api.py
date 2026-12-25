#!/usr/bin/env python3
"""Exporta todas as partidas publicas do Lichess em PGN (Python 3.9+).

Uso: py lichess_api.py --usuario pxmath
Filtros opcionais: --desde AAAA-MM-DD --ate AAAA-MM-DD
"""
import argparse
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

API = 'https://lichess.org/api/games/user/'
MAX_TENTATIVAS = 4
BLOCO = 64 * 1024
TEMPORARIOS = {408, 429, 500, 502, 503, 504}


def data_utc(texto):
    try:
        return datetime.strptime(texto, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    except ValueError as erro:
        raise argparse.ArgumentTypeError('Use AAAA-MM-DD.') from erro


def contar_partidas(caminho):
    # Cada partida exportada pelo Lichess inicia com o cabecalho Event.
    with caminho.open('rb') as arquivo:
        return sum(1 for linha in arquivo if linha.startswith(b'[Event "'))


def baixar(usuario, saida, desde=None, ate=None):
    parametros = dict(moves='true', tags='true', clocks='true',
                      evals='true', opening='true', ongoing='false',
                      finished='true')
    if desde is not None:
        parametros['since'] = int(desde.timestamp() * 1000)
    if ate is not None:
        parametros['until'] = int((ate + timedelta(days=1)).timestamp() * 1000) - 1
    # Sem max, since ou until por padrao: exporta todo o historico.
    url = API + quote(usuario, safe='') + '?' + urlencode(parametros)
    headers = {'Accept': 'application/x-chess-pgn',
               'User-Agent': 'ChessPersonalArchive/1.0'}
    saida.parent.mkdir(parents=True, exist_ok=True)
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        temporario = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', dir=saida.parent,
                    prefix=saida.name + '.', suffix='.tmp', delete=False) as arquivo:
                temporario = Path(arquivo.name)
                with urlopen(Request(url, headers=headers), timeout=120) as resposta:
                    tipo = resposta.headers.get('Content-Type', '').lower()
                    if 'application/x-chess-pgn' not in tipo and 'text/plain' not in tipo:
                        raise ValueError('Resposta nao reconhecida como PGN: ' + tipo)
                    total = 0
                    proximo_aviso = 1024 * 1024
                    while True:
                        bloco = resposta.read(BLOCO)
                        if not bloco:
                            break
                        arquivo.write(bloco)
                        total += len(bloco)
                        if total >= proximo_aviso:
                            print(f'  Recebidos {total / 1024**2:.1f} MiB...', flush=True)
                            proximo_aviso = total + 1024 * 1024
                    tamanho = resposta.headers.get('Content-Length')
                    if tamanho and tamanho.isdigit() and total != int(tamanho):
                        raise ConnectionError('Transferencia incompleta.')
            quantidade = contar_partidas(temporario)
            if quantidade == 0:
                if temporario.stat().st_size and temporario.read_bytes().strip():
                    raise ValueError('Resposta nao vazia, mas sem cabecalhos PGN.')
                print('Nenhuma partida encontrada. Arquivo anterior preservado.')
                return 0
            # Detecta respostas que terminam no meio da ultima partida.
            with temporario.open('rb') as arquivo:
                arquivo.seek(max(0, temporario.stat().st_size - 4096))
                final = arquivo.read().rstrip()
            if not re.search(rb'(?:^|\s)(?:1-0|0-1|1/2-1/2|\*)$', final):
                raise ConnectionError('O PGN terminou sem marcador de resultado.')
            temporario.replace(saida)
            return quantidade
        except HTTPError as erro:
            if erro.code == 404:
                raise RuntimeError(f'HTTP 404: usuario {usuario!r} ou endpoint nao encontrado. Confira o nome no Lichess.') from erro
            if erro.code not in TEMPORARIOS or tentativa == MAX_TENTATIVAS:
                raise RuntimeError(f'HTTP {erro.code} ao consultar o Lichess.') from erro
            espera = 60 if erro.code == 429 else 2 ** tentativa
            retry = erro.headers.get('Retry-After', '') if erro.headers else ''
            if retry.isdigit():
                espera = max(espera, int(retry))
            erro.close()
        except (URLError, TimeoutError, ConnectionError, HTTPException) as erro:
            if tentativa == MAX_TENTATIVAS:
                raise RuntimeError(f'Falha na transferencia: {erro}') from erro
            espera = 2 ** tentativa
        finally:
            if temporario is not None:
                temporario.unlink(missing_ok=True)
        print(f'  Falha temporaria. Nova tentativa em {espera}s ({tentativa}/{MAX_TENTATIVAS})...', flush=True)
        time.sleep(espera)
    raise RuntimeError('Download nao concluido.')


def principal():
    parser = argparse.ArgumentParser(description='Baixa o historico publico do Lichess em PGN.')
    parser.add_argument('--usuario', default='pxmath')
    parser.add_argument('--desde', type=data_utc, default=None)
    parser.add_argument('--ate', type=data_utc, default=None, help='Ultimo dia, inclusive (UTC).')
    parser.add_argument('--completo', action='store_true', help='Todo o historico (ja e o padrao).')
    parser.add_argument('--saida', type=Path, default=None)
    args = parser.parse_args()
    usuario = args.usuario.strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', usuario):
        parser.error('Usuario invalido.')
    if args.completo and (args.desde or args.ate):
        parser.error('--completo nao pode ser combinado com filtros de data.')
    if args.desde and args.ate and args.desde > args.ate:
        parser.error('--desde deve ser anterior ou igual a --ate.')
    partes = []
    if args.desde:
        partes.append('desde_' + args.desde.strftime('%Y-%m-%d'))
    if args.ate:
        partes.append('ate_' + args.ate.strftime('%Y-%m-%d'))
    sufixo = '_'.join(partes) or 'completo'
    saida = args.saida or Path(f'{usuario}_lichess_partidas_{sufixo}.pgn')
    print(f'Baixando partidas de {usuario} ({sufixo})...', flush=True)
    quantidade = baixar(usuario, saida, args.desde, args.ate)
    if quantidade:
        print(f'Concluido: {quantidade} partidas.')
        print(f'Arquivo: {saida.resolve()}')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(principal())
    except (RuntimeError, ValueError, OSError) as erro:
        raise SystemExit(f'Erro: {erro}. O PGN anterior foi preservado, se existente.')
    except KeyboardInterrupt:
        raise SystemExit('\nDownload cancelado. O PGN anterior foi preservado, se existente.')
