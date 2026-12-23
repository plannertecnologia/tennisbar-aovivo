# Robo Tennisbar Ao Vivo (nuvem): entra no Qlik com o usuario do robo, le o app
# "Flash de vendas Tennisbar" (venda de hoje por loja e hora), criptografa e grava live.enc.json.
# Nao imprime valores no log (repositorio publico). Roda no GitHub Actions (aovivo.yml).
import os, re, sys, json, gzip, hmac, hashlib, base64, asyncio, datetime as D
from zoneinfo import ZoneInfo
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding
from playwright.async_api import async_playwright

TENANT = 'https://talyx10.us.qlikcloud.com'
USER, PASS, APP = os.environ['QLIK_USER'], os.environ['QLIK_PASS'], os.environ['QLIK_APP'].strip()
KEY = base64.b64decode(os.environ['LIVE_KEY'])
SP = ZoneInfo('America/Sao_Paulo')

JS = r"""
async (APP) => {
  const r = await fetch('/api/v1/csrf-token', {credentials: 'include'});
  const csrf = r.headers.get('qlik-csrf-token');
  const ws = new WebSocket(`wss://${location.host}/app/${APP}?qlik-csrf-token=${encodeURIComponent(csrf)}`);
  let id = 0; const pend = {};
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; } };
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('websocket')); });
  const call = (handle, method, params) => new Promise(ok => { const i = ++id; pend[i] = ok; ws.send(JSON.stringify({jsonrpc: '2.0', id: i, handle, method, params})); });
  const od = await call(-1, 'OpenDoc', [APP]);
  if (od.error) return {erro: od.error};
  const h = od.result.qReturn.qHandle;
  const reload = (await call(h, 'GetAppLayout', [])).result.qLayout.qLastReloadTime;
  const o = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'HC'}, qHyperCubeDef: {
    qDimensions: [{qDef: {qFieldDefs: ['%DataCupomId']}}, {qDef: {qFieldDefs: ['NomeFilial']}}, {qDef: {qFieldDefs: ['%HoraCupomId']}}],
    qMeasures: [
      {qDef: {qDef: "Sum({<TipoCupom={'Venda'}>} VlrVenda)"}},
      {qDef: {qDef: "Sum({<TipoCupom={'Venda'}>} QtdVenda)"}},
      {qDef: {qDef: "Count({<TipoCupom={'Venda'}>} distinct [%FilialCupomId])"}}],
    qSuppressZero: true,
    qInitialDataFetch: [{qTop: 0, qLeft: 0, qWidth: 6, qHeight: 1600}]}}]);
  const l = await call(o.result.qReturn.qHandle, 'GetLayout', []);
  ws.close();
  if (l.error) return {erro: l.error};
  const hc = l.result.qLayout.qHyperCube;
  return {reload, total: hc.qSize.qcy, linhas: (hc.qDataPages[0] || {qMatrix: []}).qMatrix.map(r => [r[0].qNum, r[0].qText, r[1].qText, r[2].qText, r[3].qNum, r[4].qNum, r[5].qNum])};
}
"""

async def ler():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        await pg.goto(TENANT, wait_until='domcontentloaded')
        try:
            await pg.wait_for_selector('input[type=email], input[name=username], input[name=email]', timeout=45000)
            await pg.fill('input[type=email], input[name=username], input[name=email]', USER)
            await pg.keyboard.press('Enter')
            await pg.wait_for_selector('input[type=password]', timeout=45000)
            await pg.fill('input[type=password]', PASS)
            await pg.keyboard.press('Enter')
            await pg.wait_for_url(lambda u: 'talyx10.us.qlikcloud.com' in u and 'login' not in u, timeout=60000)
        except Exception:
            print('FALHOU NO LOGIN. Endereco:', pg.url.split('?')[0])
            print('Tela:', ' '.join((await pg.inner_text('body'))[:500].split()))
            sys.exit(1)
        res = await pg.evaluate(JS, APP)
        await b.close()
        return res

def main():
    agora = D.datetime.now(SP)
    res = asyncio.run(ler())
    if 'erro' in res:
        print('Erro no Qlik:', res['erro']); sys.exit(1)
    rl = D.datetime.fromisoformat(res['reload'].replace('Z', '+00:00')).astimezone(SP)
    print('login ok; ultimo reload do Qlik:', rl.strftime('%d/%m %H:%M'))
    if rl.date() != agora.date():
        print('O Qlik ainda nao recarregou hoje; nada a publicar.'); return
    if res['total'] > len(res['linhas']):
        print('ATENCAO: mais linhas do que o lido', res['total'])
    hoje = agora.date()
    validas = {hoje, hoje - D.timedelta(days=364), hoje.replace(year=hoje.year - 1)}
    agg, fora, datas = {}, set(), set()
    for dnum, dtxt, nome, hora, v, q, c in res['linhas']:
        try: dia = D.date(1899, 12, 30) + D.timedelta(days=int(float(dnum if dnum == dnum else dtxt)))
        except Exception: continue
        datas.add(dia)
        if dia not in validas: continue
        m = re.match(r'^BAR (\d{2}) - ', nome or '')
        if not m:
            fora.add(nome); continue
        try: h = int(float(hora))
        except Exception: h = 0
        k = (dia.isoformat(), 'BAR ' + m.group(1), h)
        a = agg.setdefault(k, [0.0, 0.0, 0])
        a[0] += v if v == v else 0; a[1] += q if q == q else 0; a[2] += int(c) if c == c else 0
    print('datas no Flash:', sorted(d.strftime('%d/%m/%Y') for d in datas))
    if hoje not in datas:
        print('O Flash ainda nao tem venda de hoje.')
    if fora: print('Filiais fora do padrao "BAR NN - " (ignoradas):', sorted(fora))
    if not agg:
        print('Nada de hoje nem do comparativo no Flash; nada a publicar.'); return
    r = [[d, l, h, round(a[0], 2), round(a[1]), a[2]] for (d, l, h), a in sorted(agg.items())]
    corpo = json.dumps(r, separators=(',', ':'))
    sig = hashlib.sha1((corpo + rl.isoformat()).encode()).hexdigest()
    if os.path.exists('live.sig') and open('live.sig').read().strip() == sig:
        print('Sem mudanca desde a ultima publicacao.'); return
    out = {'ts': rl.strftime('%Y-%m-%d %H:%M'), 'hoje': hoje.isoformat(), 'fonte': 'qlik', 'r': r}
    gz = gzip.compress(json.dumps(out, separators=(',', ':')).encode())
    iv = os.urandom(16)
    pd = padding.PKCS7(128).padder(); pt = pd.update(gz) + pd.finalize()
    en = Cipher(algorithms.AES(KEY[:32]), modes.CBC(iv)).encryptor(); ct = en.update(pt) + en.finalize()
    mac = hmac.new(KEY[32:], iv + ct, hashlib.sha256).digest()
    B = lambda x: base64.b64encode(x).decode()
    json.dump({'v': 'L1', 'iv': B(iv), 'ct': B(ct), 'mac': B(mac)}, open('live.enc.json', 'w'))
    open('live.sig', 'w').write(sig)
    print(f'publicado: hoje com {len(set(x[1] for x in r if x[0]==hoje.isoformat()))} lojas, comparativo com {len(set(x[1] for x in r if x[0]!=hoje.isoformat()))} lojas; Qlik das {rl.strftime("%H:%M")}')

main()
