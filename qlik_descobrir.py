# Entra no Qlik Cloud com o usuario do robo e lista SO a estrutura do app (tabelas, campos,
# medidas mestre). Nao imprime nenhum valor de venda. Uso: GitHub Actions (descobrir.yml).
import os, json, sys, asyncio
from playwright.async_api import async_playwright

TENANT = 'https://talyx10.us.qlikcloud.com'
USER, PASS, APP = os.environ['QLIK_USER'], os.environ['QLIK_PASS'], os.environ['QLIK_APP'].strip()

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
  const tk = await call(h, 'GetTablesAndKeys', [{qcx: 1000, qcy: 1000}, {qcx: 0, qcy: 0}, 30, true, false]);
  const tabelas = (tk.result.qtr || []).map(t => ({tabela: t.qName, linhas: t.qNoOfRows, campos: t.qFields.map(f => f.qName)}));
  const mo = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'ML'}, qMeasureListDef: {qType: 'measure', qData: {t: '/qMetaDef/title', d: '/qMeasure/qDef'}}}]);
  const ml = await call(mo.result.qReturn.qHandle, 'GetLayout', []);
  const medidas = ((ml.result.qLayout.qMeasureList || {}).qItems || []).map(m => [m.qData.t, m.qData.d]);
  const reload = (await call(h, 'GetAppLayout', [])).result.qLayout.qLastReloadTime;
  // valores distintos de campos de controle (sem valores de venda)
  const cube = async (dims, meas, n) => {
    const o = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'HC'}, qHyperCubeDef: {
      qDimensions: dims.map(d => ({qDef: {qFieldDefs: [d]}})),
      qMeasures: meas.map(m => ({qDef: {qDef: m}})),
      qInitialDataFetch: [{qTop: 0, qLeft: 0, qWidth: dims.length + meas.length, qHeight: n}]}}]);
    const l = await call(o.result.qReturn.qHandle, 'GetLayout', []);
    if (l.error) return [['ERRO ' + JSON.stringify(l.error)]];
    const hc = l.result.qLayout.qHyperCube;
    return [['(total de combinacoes: ' + hc.qSize.qcy + ')']].concat((hc.qDataPages[0] || {qMatrix: []}).qMatrix.map(r => r.map(c => c.qText)));
  };
  const valores = {};
  for (const f of ['Periodo', 'Flag_Hoje', 'Flag_AteAgora', 'Flag_HoraCheia', 'TipoCupom', 'FlgTaxa', 'TaxaRef', 'FaixaValorVenda'])
    valores[f] = await cube([f], [], 50);
  valores['%DataCupomId'] = await cube(['%DataCupomId'], ['Count(distinct %FilialId)'], 60);
  valores['%HoraCupomId (10)'] = await cube(['%HoraCupomId'], [], 10);
  valores['%HoraMinutoSegundo (5)'] = await cube(['%HoraMinutoSegundo'], [], 5);
  valores['NomeFilial'] = await cube(['NomeFilial'], [], 100);
  valores['LinhaProduto'] = await cube(['LinhaProduto'], [], 40);
  valores['GrupoProduto'] = await cube(['GrupoProduto'], [], 40);
  valores['%Linha'] = await cube(['%Linha'], [], 20);
  const vars = {};
  for (const v of ['vToday', 'vHoje', 'vAgora', 'vHora']) {
    const r = await call(h, 'GetVariableByName', [v]);
    if (r.result && r.result.qReturn && r.result.qReturn.qHandle) {
      const p = await call(r.result.qReturn.qHandle, 'GetProperties', []);
      vars[v] = p.result.qProp.qDefinition;
    }
  }
  const fd = {};
  for (const f of ['VlrMetaPro', 'VlrVendaLiquida', 'VlrMeta']) {
    const r = await call(h, 'GetFieldDescription', [f]);
    fd[f] = r.result ? {tabelas: r.result.qReturn.qSrcTables, distintos: r.result.qReturn.qCardinal} : 'nao existe';
  }
  ws.close();
  return {ultimo_reload: reload, tabelas, medidas, valores, vars, fd};
}
"""

async def main():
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
        except Exception as e:
            print('FALHOU NO LOGIN. Endereco atual:', pg.url.split('?')[0])
            txt = (await pg.inner_text('body'))[:600]
            print('Texto da tela:', ' '.join(txt.split()))
            sys.exit(1)
        print('login ok')
        res = await pg.evaluate(JS, APP)
        if 'erro' in res:
            print('Erro ao abrir o app:', res['erro']); sys.exit(1)
        print('Ultimo reload do app:', res['ultimo_reload'])
        for t in res['tabelas']:
            print(f"\nTABELA {t['tabela']} ({t['linhas']} linhas)")
            print('  ' + ' | '.join(t['campos']))
        print('\nMEDIDAS MESTRE')
        for t, d in res['medidas']:
            print(f'  {t} = {d}')
        print('\nVARIAVEIS', json.dumps(res['vars'], ensure_ascii=False))
        print('CAMPOS DE META', json.dumps(res['fd'], ensure_ascii=False))
        for f, rows in res['valores'].items():
            print(f'\nVALORES {f}')
            for r in rows: print('  ' + ' | '.join(r))
        await b.close()

asyncio.run(main())
