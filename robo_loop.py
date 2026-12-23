# Mantem o robo rodando dentro do proprio GitHub, sem depender do agendamento do GitHub:
# a cada 5 min (07:50-23:00) atualiza o ao vivo e, as 07:20 e 12:20, a base. De madrugada so espera.
# Cada execucao dura ~5h40; no fim o workflow chama a si mesmo de novo.
import subprocess, time, datetime, os, sys
from zoneinfo import ZoneInfo
SP = ZoneInfo('America/Sao_Paulo')
INI, FIM = (7, 50), (23, 0)          # janela do ao vivo
BASES = [(7, 20), (12, 20)]           # horarios da base
LIMITE = time.time() + 5 * 3600 + 40 * 60

def sh(*c):
    return subprocess.run(list(c), capture_output=True, text=True)

def grava(arqs, msg):
    sh('git', 'add', *arqs)
    if sh('git', 'diff', '--cached', '--quiet').returncode == 0:
        return
    sh('git', 'commit', '-m', msg)
    for _ in range(3):
        sh('git', 'pull', '--rebase', '-X', 'theirs')
        if sh('git', 'push').returncode == 0: return
        time.sleep(5)
    print('aviso: push falhou')

sh('git', 'config', 'user.name', 'robo-tennisbar'); sh('git', 'config', 'user.email', 'robo@users.noreply.github.com')
feitas = set(); inicio = time.time()
try:
    while time.time() < LIMITE:
        t0 = time.time()
        agora = datetime.datetime.now(SP); hm = (agora.hour, agora.minute)
        for b in BASES:
            chave = (agora.date(), b)
            if b <= hm < (b[0] + 2, b[1]) and chave not in feitas:
                feitas.add(chave)
                r = subprocess.run([sys.executable, 'qlik_base.py']); print('base', agora.strftime('%H:%M'), 'ok' if r.returncode == 0 else 'falhou', flush=True)
                if r.returncode == 0: grava(['base.enc.json'], 'base ' + agora.strftime('%d/%m %H:%M'))
        if INI <= hm < FIM:
            r = subprocess.run([sys.executable, 'qlik_aovivo.py'])
            if r.returncode == 0: grava(['live.enc.json', 'live.sig'], 'ao vivo ' + agora.strftime('%d/%m %H:%M'))
        time.sleep(max(30, 300 - (time.time() - t0)))
finally:
    # so se chama de novo se rodou pelo menos 10 min (evita ficar reiniciando se algo quebrar logo no inicio)
    open('continuar.txt', 'w').write('1' if time.time() - inicio > 600 else '0')
