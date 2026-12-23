# Lista os apps que o usuario do robo enxerga e, para os apps pedidos, a ESTRUTURA
# (tabelas, campos, medidas mestre e o periodo das datas). Nao imprime valores de venda/estoque.
import os, sys, json, asyncio
from playwright.async_api import async_playwright
TENANT = 'https://talyx10.us.qlikcloud.com'
USER, PASS = os.environ['QLIK_USER'], os.environ['QLIK_PASS']
APPS = [a.strip() for a in os.environ.get('APPS', '').split(',') if a.strip()]

LISTA = r"""
async () => {
  const out = []; let url = '/api/v1/items?resourceType=app&limit=100';
  while (url && out.length < 500) {
    const j = await (await fetch(url, {credentials: 'include'})).json();
    for (const it of j.data || []) out.push([it.name, it.resourceId, (it.resourceAttributes || {}).lastReloadTime || it.updatedAt]);
    url = j.links && j.links.next ? j.links.next.href.replace(/^https?:\/\/[^/]+/, '') : null;
  }
  return out;
}
"""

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
  const lay = (await call(h, 'GetAppLayout', [])).result.qLayout;
  const tk = await call(h, 'GetTablesAndKeys', [{qcx: 1000, qcy: 1000}, {qcx: 0, qcy: 0}, 30, true, false]);
  const tabelas = (tk.result.qtr || []).map(t => ({tabela: t.qName, linhas: t.qNoOfRows, campos: t.qFields.map(f => f.qName)}));
  const mo = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'ML'}, qMeasureListDef: {qType: 'measure', qData: {t: '/qMetaDef/title', d: '/qMeasure/qDef'}}}]);
  const ml = await call(mo.result.qReturn.qHandle, 'GetLayout', []);
  const medidas = ((ml.result.qLayout.qMeasureList || {}).qItems || []).map(m => [m.qData.t, m.qData.d]);
  const campos = [...new Set(tabelas.flatMap(t => t.campos))].filter(f => /(^|_|%)(data|date|dia|ano|mes|anomes|periodo|semana)/i.test(f) && !/^(%?)(vlr|qtd|valor|preco|custo)/i.test(f) && !/dias|vlr|qtd|valor|preco|custo/i.test(f)).slice(0, 25);
  const datas = {};
  for (const f of campos) {
    const o = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'HC'}, qHyperCubeDef: {qDimensions: [], qMeasures: [
      {qDef: {qDef: `Min([${f}])`}}, {qDef: {qDef: `Max([${f}])`}}, {qDef: {qDef: `Count(distinct [${f}])`}}, {qDef: {qDef: `MinString([${f}])`}}, {qDef: {qDef: `MaxString([${f}])`}}],
      qInitialDataFetch: [{qTop: 0, qLeft: 0, qWidth: 5, qHeight: 1}]}}]);
    const l = await call(o.result.qReturn.qHandle, 'GetLayout', []);
    try { const m = l.result.qLayout.qHyperCube.qDataPages[0].qMatrix[0]; datas[f] = m.map(c => c.qText); } catch (e) { datas[f] = 'erro'; }
  }
  ws.close();
  return {titulo: lay.qTitle, reload: lay.qLastReloadTime, tabelas, medidas, datas};
}
"""

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page()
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
            print('FALHOU NO LOGIN:', pg.url.split('?')[0]); sys.exit(1)
        print('login ok')
        await pg.goto(TENANT + '/explore/spaces', wait_until='domcontentloaded')
        print('\nAPPS QUE O USUARIO ENXERGA (nome | id | ultima recarga)')
        for n, i, t in await pg.evaluate(LISTA): print(f'  {n} | {i} | {t}')
        for app in APPS:
            res = await pg.evaluate(JS, app)
            print('\n' + '=' * 70)
            if 'erro' in res: print('APP', app, 'ERRO', res['erro']); continue
            print('APP', res['titulo'], '|', app, '| reload', res['reload'])
            for t in res['tabelas']:
                print(f"\nTABELA {t['tabela']} ({t['linhas']} linhas)\n  " + ' | '.join(t['campos']))
            print('\nMEDIDAS MESTRE')
            for t, d in res['medidas']: print(f'  {t} = {d}')
            print('\nPERIODO DOS CAMPOS DE DATA (min | max | distintos | minTexto | maxTexto)')
            for f, v in res['datas'].items(): print(f'  {f}: {v}')
        await b.close()
asyncio.run(main())
