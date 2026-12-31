# Robo Tennisbar Ao Vivo (nuvem): entra no Qlik com o usuario do robo, le o app
# "Flash de vendas Tennisbar" (venda de hoje por loja e hora), le os produtos vendidos hoje
# (loja, produto, cor e tamanho), criptografa e grava live.enc.json.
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

# Produtos vendidos hoje. Tenta primeiro o Flash (mesma recarga da venda por hora) e, se ele nao
# tiver o codigo do produto, usa o Vendas (V2), o mesmo app da base.
APP_V2 = '2b6f59ba-8249-4098-b624-46aa8016bfaf'
JS_PROD = r"""
async ([APP, V2, HOJE]) => {
  const r = await fetch('/api/v1/csrf-token', {credentials: 'include'});
  const csrf = r.headers.get('qlik-csrf-token');
  const ws = new WebSocket(`wss://${location.host}/app/${APP}?qlik-csrf-token=${encodeURIComponent(csrf)}`);
  let id = 0; const pend = {};
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; } };
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('websocket')); });
  const call = (handle, method, params) => new Promise(ok => { const i = ++id; pend[i] = ok; ws.send(JSON.stringify({jsonrpc: '2.0', id: i, handle, method, params})); });
  try {
    const od = await call(-1, 'OpenDoc', [APP]);
    if (od.error) return {erro: JSON.stringify(od.error)};
    const h = od.result.qReturn.qHandle;
    const reload = (await call(h, 'GetAppLayout', [])).result.qLayout.qLastReloadTime;
    const tk = await call(h, 'GetTablesAndKeys', [{qcx: 1000, qcy: 1000}, {qcx: 0, qcy: 0}, 30, true, false]);
    const campos = [...new Set(((tk.result || {}).qtr || []).flatMap(t => t.qFields.map(f => f.qName)))];
    const norm = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');
    const acha = nomes => { for (const n of nomes) { const f = campos.find(c => c === n) || campos.find(c => norm(c) === norm(n)); if (f) return f; } return null; };
    const F = {
      data: V2 ? 'data_cupom_id' : '%DataCupomId', loja: V2 ? 'Filial' : 'NomeFilial',
      cod: acha(['CodProduto', 'CodigoProduto', '%CodProduto', 'CodProdutoId', '%ProdutoId', '%CodProdutoId', 'IdProduto', 'ProdutoId']),
      cor: acha(['cod_nome_cor', 'CodNomeCor', 'CodCor', 'CodCorProduto', '%CorId', 'CorProduto', 'Cor']),
      tam: acha(['Tamanho', 'TamanhoProduto', 'CodTamanho', '%TamanhoId', 'Grade']),
      custo: acha(['VlrCustoMercadoriaVendida', 'VlrCustoVenda', 'VlrCusto', 'CustoVenda'])};
    if (!F.cod) return {semcampo: true, parecidos: campos.filter(c => /prod|cor$|cor_|tam|ref|sku/i.test(c)).slice(0, 40)};
    const dims = [F.data, F.loja, F.cod, F.cor, F.tam].map(f => f ? `[${f}]` : "='-'");
    const [V, Q] = V2 ? ['VlrVendaLiquida', 'QtdVendaLiquida'] : ['VlrVenda', 'QtdVenda'];
    // o Flash so guarda poucos dias: le tudo e o Python separa hoje; no Vendas (V2) ja filtra aqui
    const S = V2 ? `{<TipoCupom={'Venda'}, [${F.data}]={">=${HOJE}<=${HOJE}"}>}` : `{<TipoCupom={'Venda'}>}`;
    const meas = [`Sum(${S} ${V})`, `Sum(${S} ${Q})`, F.custo ? `Sum(${S} [${F.custo}])` : '0'];
    const o = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'HC'}, qHyperCubeDef: {
      qDimensions: dims.map(d => ({qDef: {qFieldDefs: [d]}})), qMeasures: meas.map(m => ({qDef: {qDef: m}})), qSuppressZero: true}}]);
    if (o.error) return {erro: JSON.stringify(o.error)};
    const oh = o.result.qReturn.qHandle, lay = await call(oh, 'GetLayout', []);
    if (lay.error || lay.result.qLayout.qHyperCube.qError) return {erro: JSON.stringify(lay.error || lay.result.qLayout.qHyperCube.qError)};
    const N = lay.result.qLayout.qHyperCube.qSize.qcy, H = 1000, linhas = [];
    for (let top = 0; top < N; top += H) {
      const p = await call(oh, 'GetHyperCubeData', ['/qHyperCubeDef', [{qTop: top, qLeft: 0, qWidth: 8, qHeight: H}]]);
      if (p.error) return {erro: JSON.stringify(p.error)};
      for (const x of p.result.qDataPages[0].qMatrix)
        linhas.push([x[0].qNum, x[1].qText, x[2].qText, F.cor && !x[3].qIsNull ? x[3].qText : '', F.tam && !x[4].qIsNull ? x[4].qText : '', x[5].qNum, x[6].qNum, x[7].qNum]);
    }
    return {reload, campos: F, linhas};
  } finally { ws.close(); }
}
"""
async def ler_produtos(pg, hoje):
    """[[loja, produto, cor, venda, pecas, custo ou None, tamanho]] de hoje. Falha aqui nunca derruba a venda por hora."""
    serial = (hoje - D.date(1899, 12, 30)).days
    for nome, app, v2 in (('Flash', APP, False), ('Vendas (V2)', APP_V2, True)):
        try:
            r = await asyncio.wait_for(pg.evaluate(JS_PROD, [app, v2, serial]), 90)
        except Exception as e:
            print(f'produtos: {nome} falhou ({type(e).__name__})'); continue
        if r.get('erro'): print(f'produtos: erro no {nome}:', r['erro']); continue
        if r.get('semcampo'): print(f'produtos: {nome} nao tem codigo de produto. Campos parecidos:', r['parecidos']); continue
        agg = monta_produtos(r['linhas'], serial, bool(r['campos']['custo']))
        print(f'produtos: {nome} com {len(agg)} linhas de hoje; campos usados:', r['campos'])
        if agg: return agg, nome
    return [], ''

def monta_produtos(linhas, serial, tem_custo):
    ok = lambda x: isinstance(x, (int, float)) and x == x
    agg = {}
    for d, fil, cod, cor, tam, v, q, c in linhas:
        m = re.match(r'^\s*BAR\s*(\d{2})\s*-', fil or '')
        if not m or not cod or cod == '-' or not ok(d) or int(d) != serial: continue
        a = agg.setdefault(('BAR ' + m.group(1), cod.strip(), (cor or '').strip(), (tam or '').strip()), [0.0, 0.0, 0.0])
        a[0] += v if ok(v) else 0; a[1] += q if ok(q) else 0; a[2] += c if ok(c) else 0
    return [[l, p, k, round(a[0], 2), round(a[1]), round(a[2], 2) if tem_custo else None, t]
            for (l, p, k, t), a in sorted(agg.items()) if a[0] or a[1]]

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
        if 'erro' not in res:
            res['p'], res['pfonte'] = await ler_produtos(pg, D.datetime.now(SP).date())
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
    out = {'ts': rl.strftime('%Y-%m-%d %H:%M'), 'pub': agora.strftime('%Y-%m-%d %H:%M:%S'), 'hoje': hoje.isoformat(), 'fonte': 'qlik', 'r': r, 'p': res.get('p', []), 'pfonte': res.get('pfonte', '')}
    gz = gzip.compress(json.dumps(out, separators=(',', ':')).encode())
    iv = os.urandom(16)
    pd = padding.PKCS7(128).padder(); pt = pd.update(gz) + pd.finalize()
    en = Cipher(algorithms.AES(KEY[:32]), modes.CBC(iv)).encryptor(); ct = en.update(pt) + en.finalize()
    mac = hmac.new(KEY[32:], iv + ct, hashlib.sha256).digest()
    B = lambda x: base64.b64encode(x).decode()
    json.dump({'v': 'L1', 'iv': B(iv), 'ct': B(ct), 'mac': B(mac)}, open('live.enc.json', 'w'))
    open('live.sig', 'w').write(sig)
    print(f'publicado: hoje com {len(set(x[1] for x in r if x[0]==hoje.isoformat()))} lojas, comparativo com {len(set(x[1] for x in r if x[0]!=hoje.isoformat()))} lojas, {len(out["p"])} linhas de produto; Qlik das {rl.strftime("%H:%M")}')

if __name__ == '__main__':
    main()
