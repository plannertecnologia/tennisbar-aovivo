# Robo Tennisbar Base (nuvem): le o Qlik (app Vendas (V2)) e monta a base do app Real Time
# (venda por dia/loja/produto/tamanho de nov-dez dos 2 anos, estoque atual e meta),
# criptografa com a senha do app e grava base.enc.json. Nao imprime valores no log.
import os, re, sys, json, gzip, base64, asyncio, datetime, collections as C
from zoneinfo import ZoneInfo
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import hmac, hashlib
from playwright.async_api import async_playwright

TENANT = 'https://talyx10.us.qlikcloud.com'
APP = '2b6f59ba-8249-4098-b624-46aa8016bfaf'   # Vendas (V2) - Tennisbar
USER, PASS = os.environ['QLIK_USER'], os.environ['QLIK_PASS']
KEY = base64.b64decode(os.environ['LIVE_KEY'])
_dp = os.environ['DATA_PASS'].strip().strip('"').strip("'").strip()
if ':' not in _dp: _dp = 'rodrigo.velame:' + _dp
_u, _p = _dp.split(':', 1)
DATA_PASS = (_u.strip().lower() + ':' + _p.strip()).encode()
SALT = base64.b64decode('NGkNMZPQ8CxVNXNkKDznWg==')   # mesmo sal do app: quem ja entrou continua conectado
_ck = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=SALT, iterations=250000).derive(DATA_PASS)
try:
    AESGCM(_ck).decrypt(base64.b64decode('2GvH2VhI0RXt/uMD'), base64.b64decode('+6VnGKe7Cjf7M+BF4sYR1G50qbmOHKrdYX3Dow=='), None)
except Exception:
    print('DATA_PASS errado: confira o segredo (usuario:senha do app). Nada foi publicado.'); sys.exit(1)
SP = ZoneInfo('America/Sao_Paulo')
EP = datetime.date(1899, 12, 30)
ser = lambda d: (d - EP).days

hoje = datetime.datetime.now(SP).date()
ontem = hoje - datetime.timedelta(days=1)
ini = (hoje.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)          # 1o dia do mes anterior
ini_ly = ini.replace(year=ini.year - 1) - datetime.timedelta(days=7)
fim_ly = ontem.replace(year=ontem.year - 1) + datetime.timedelta(days=45)
FILTRO = f'data_cupom_id={{">={ser(ini)}<={ser(ontem)}", ">={ser(ini_ly)}<={ser(fim_ly)}"}}'

JS = r"""
async ([APP, FILTRO]) => {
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
  const cube = async (dims, meas, extra) => {
    const def = {qDimensions: dims.map(d => ({qDef: {qFieldDefs: [d]}, qNullSuppression: true})),
                 qMeasures: meas.map(m => ({qDef: {qDef: m}})), qSuppressZero: true, ...(extra || {})};
    const o = await call(h, 'CreateSessionObject', [{qInfo: {qType: 'HC'}, qHyperCubeDef: def}]);
    if (o.error) return {erro: o.error};
    const oh = o.result.qReturn.qHandle;
    const lay = await call(oh, 'GetLayout', []);
    if (lay.error) return {erro: lay.error};
    const W = dims.length + meas.length, H = Math.floor(9000 / W), N = lay.result.qLayout.qHyperCube.qSize.qcy;
    const out = [];
    for (let top = 0; top < N; top += H) {
      const p = await call(oh, 'GetHyperCubeData', ['/qHyperCubeDef', [{qTop: top, qLeft: 0, qWidth: W, qHeight: H}]]);
      if (p.error) return {erro: p.error};
      for (const row of p.result.qDataPages[0].qMatrix)
        out.push(row.map((c, i) => i < dims.length ? (c.qIsNull ? null : [c.qText, c.qNum]) : c.qNum));
    }
    return {n: N, rows: out};
  };
  const S = `{<${FILTRO}>}`;
  const SV = `{<${FILTRO}, TipoCupom={'Venda'}>}`;   // venda bruta (sem trocas), igual ao relatorio da diretoria
  const venda = await cube(['data_cupom_id', 'Filial', 'CodProduto', 'cod_nome_cor', 'Tamanho'],
    [`Sum(${SV} VlrVendaLiquida)`, `Sum(${SV} QtdVendaLiquida)`, `Sum(${SV} (VlrVendaLiquida - VlrCustoMercadoriaVendida))`]);
  const est = await cube(['Filial', 'CodProduto', 'cod_nome_cor', 'Tamanho'],
    ['Sum({<AnoCupom=,MesCupom=,SemanaCupom=,DiaCupom=,DataCupom=,data_cupom_id=>} QtdEstoqueAtual)']);
  const meta = await cube(['data_cupom_id', 'Filial'], [`Sum(${S} VlrMetaMes)`]);
  const prod = await cube(['CodProduto', 'Produto', 'TipoProduto', 'GrupoProduto', 'SexoTipoProduto', 'GriffeProduto', 'RefFabricanteProduto'], ['1'], {qSuppressZero: false});
  const cor = await cube(['cod_nome_cor', 'Cor'], ['1'], {qSuppressZero: false});
  const reg = await cube(['Filial', 'Regional'], ['1'], {qSuppressZero: false});
  ws.close();
  return {reload, venda, est, meta, prod, cor, reg};
}
"""

async def ler():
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
        res = await pg.evaluate(JS, [APP, FILTRO])
        await b.close()
        return res

MES = ['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez']
def loja(txt):
    m = re.match(r'^\s*BAR\s*(\d{2})\s*-\s*(.+)$', txt or '')
    return f'BAR {m.group(1)} - {m.group(2).strip()}' if m else None

res = asyncio.run(ler())
for k in ('venda', 'est', 'meta', 'prod', 'cor', 'reg'):
    if 'erro' in res.get(k, {}) or 'erro' in res:
        print('ERRO no Qlik em', k, res.get(k, res).get('erro')); sys.exit(1)
    print(f'{k}: {res[k]["n"]} linhas lidas')
rl = datetime.datetime.fromisoformat(res['reload'].replace('Z', '+00:00')).astimezone(SP)
print('ultima recarga do Qlik:', rl.strftime('%d/%m %H:%M'), '| periodo:', ini.strftime('%d/%m/%Y'), 'a', ontem.strftime('%d/%m/%Y'), '+ comparativo')

prod = {r[0][0]: [x[0] if x else '' for x in r[1:7]] for r in res['prod']['rows'] if r[0]}
cor = {r[0][0]: (r[1][0] if r[1] else '') for r in res['cor']['rows'] if r[0]}
reg = {}
for r in res['reg']['rows']:
    if r[0] and r[1]: reg[r[0][0]] = r[1][0]
fora = set()
def linha(dnum, fil, cp, cc, tam, v, q, mg, est, meta, mflag):
    lj = loja(fil)
    if not lj:
        fora.add(fil); return None
    p = prod.get(cp, ['', '', '', '', '', ''])
    z = [None] * 33
    d = EP + datetime.timedelta(days=int(dnum))
    z[0] = d.day; z[1] = d.year; z[2] = lj; z[3] = MES[d.month - 1]
    z[4] = p[1]; z[5] = p[2]; z[6] = p[3]; z[7] = p[0]; z[9] = cp; z[10] = tam; z[11] = p[4]; z[12] = cc
    z[14] = v; z[15] = q; z[16] = est; z[19] = p[5]; z[21] = cor.get(cc, ''); z[23] = mg
    z[25] = lj[4:6]; z[26] = datetime.datetime(d.year, d.month, d.day); z[27] = reg.get(fil, 'Sem regional'); z[28] = ''
    z[31] = meta; z[32] = mflag
    return z
rows = []
for dim_d, dim_f, dim_p, dim_c, dim_t, v, q, mg in res['venda']['rows']:
    if not (dim_d and dim_f and dim_p): continue
    z = linha(dim_d[1], dim_f[0], dim_p[0], dim_c[0] if dim_c else '', dim_t[0] if dim_t else '', v or 0, q or 0, mg or 0, 0, 0, 0)
    if z: rows.append(z)
for dim_f, dim_p, dim_c, dim_t, q in res['est']['rows']:
    if not (dim_f and dim_p) or not q: continue
    z = linha(ser(ontem), dim_f[0], dim_p[0], dim_c[0] if dim_c else '', dim_t[0] if dim_t else '', 0, 0, 0, q, 0, 0)
    if z: rows.append(z)
# meta diaria: arquivo metas.enc.json (criptografado); a meta do Qlik vai a parte para conferencia
def abre_l1(arq):
    j = json.load(open(arq)); iv, ct = base64.b64decode(j['iv']), base64.b64decode(j['ct'])
    assert hmac.compare_digest(hmac.new(KEY[32:], iv + ct, hashlib.sha256).digest(), base64.b64decode(j['mac']))
    d = Cipher(algorithms.AES(KEY[:32]), modes.CBC(iv)).decryptor(); pt = d.update(ct) + d.finalize()
    u = padding.PKCS7(128).unpadder(); return json.loads(gzip.decompress(u.update(pt) + u.finalize()))
nomes = {}
for r in rows: nomes.setdefault(r[2][:6], r[2])
n_meta = 0
if os.path.exists('metas.enc.json'):
    for ds, cod, m in abre_l1('metas.enc.json'):
        if cod not in nomes: continue
        d = datetime.date.fromisoformat(ds)
        z = [None] * 33; z[0] = d.day; z[1] = d.year; z[2] = nomes[cod]; z[3] = MES[d.month - 1]
        z[25] = cod[4:6]; z[26] = datetime.datetime(d.year, d.month, d.day); z[27] = 'Sem regional'; z[28] = ''
        for k in (14, 15, 16, 23): z[k] = 0
        z[31] = m; z[32] = 1; rows.append(z); n_meta += 1
print('metas do arquivo:', n_meta)
cota_q = [[int(r[0][1]), loja(r[1][0]), r[2]] for r in res['meta']['rows'] if r[0] and r[1] and r[2] and loja(r[1][0])]
if fora: print('filiais fora do padrao BAR NN (ignoradas):', sorted(f for f in fora if f)[:40])
lojas = {r[2] for r in rows if r[14]}
print('lojas com venda:', len(lojas), '| linhas montadas:', len(rows))
if len(lojas) < 20:
    print('Poucas lojas; nao publiquei para nao estragar o app.'); sys.exit(1)

CUT = datetime.datetime(hoje.year, hoje.month, hoje.day)
SRC = f'Qlik · Vendas (V2) · até {ontem.strftime("%d/%m/%Y")}'
G=['FEMININO','MASCULINO','INFANTIL'];GI={g:i for i,g in enumerate(G)}
def n1(t):
  m=re.match(r'\s*(\d+)',str(t or ''));return int(m.group(1)) if m else None
def named(d):
  d=(d or '').upper()
  if re.search(r'\bINF|JUV|KIDS|BABY|INFANTIL',d): return 'INFANTIL'
  if 'FEM' in d: return 'FEMININO'
  if 'MASC' in d: return 'MASCULINO'
  return None
def named2(d):
  d=(d or '').upper()
  if re.search(r'\bINF|JUV|KIDS|BABY|INFANTIL|\bGS\b|\bPS\b|\bTD\b',d): return 'INFANTIL'
  if re.search(r'UNISS?EX',d): return 'UNISSEX'
  if 'FEMININ' in d: return 'FEMININO'
  if 'MASCULIN' in d: return 'MASCULINO'
  return None
# REGRA DE GENERO DOS CALCADOS (quem manda e a numeracao; o cadastro so diz se o produto e unissex):
#   ate 33 = infantil | 34 a 38 = feminino | 40 em diante = masculino
#   39 esta nas duas faixas = vale o cadastro (feminino ou masculino)
#   produto unissex, do 34 para cima = 50% feminino e 50% masculino
#   grade com barra (37/38, chinelos) = unissex, 50/50; se comecar abaixo de 33 = infantil
MEIO=[('FEMININO',0.5),('MASCULINO',0.5)]
def gen_num(g,tam):
  n=n1(tam)
  if n is None: return None
  if '/' in str(tam): return [('INFANTIL',1.0)] if n<33 else MEIO
  if n<=33: return [('INFANTIL',1.0)]
  if g=='UNISSEX': return MEIO
  if n<=38: return [('FEMININO',1.0)]
  if n>=40: return [('MASCULINO',1.0)]
  return [(g,1.0)] if g in ('FEMININO','MASCULINO') else MEIO
def gcad(r): return named2(r[7]) or r[6]
br=C.defaultdict(lambda:[0.0,0.0])
for r in rows:
  if not r[7] or r[5]!='CALÇADOS': continue
  for g,w in gen_num(gcad(r),r[10]) or []:
    if g=='FEMININO': br[r[11]][0]+=abs(r[14] or 0)*w
    elif g=='MASCULINO': br[r[11]][1]+=abs(r[14] or 0)*w
tf=sum(v[0] for v in br.values());tm=sum(v[1] for v in br.values());rede=tf/(tf+tm)
ratio={k:v[0]/(v[0]+v[1]) for k,v in br.items() if v[0]+v[1]>=5000}
def parts(r):
  g=gcad(r)
  if r[5]=='CALÇADOS':
    p=gen_num(g,r[10])
    if p: return p
    if g=='UNISSEX': return MEIO
  if g in GI: return [(g,1.0)]
  nm=named(r[7])
  if nm: return [(nm,1.0)]
  f=ratio.get(r[11],rede);return [('FEMININO',f),('MASCULINO',1-f)]
ep=datetime.datetime(1970,1,1)
stores=[];sm={};prods=[];pm={};agg={};num={};numE={};est=C.defaultdict(float);cota=C.defaultdict(float)
mks=[];mi={};grs=[];gri={}
def S(r):
  c=str(r[2]).split(' - ')[0].strip()
  if c not in sm: sm[c]=len(stores);stores.append([c,str(r[2]).split(' - ',1)[1].strip(),r[27] if r[27] and r[27]!='SEM CADASTRO' else 'Sem regional',r[28] if r[28] and r[28]!='-' else ''])
  return sm[c]
for r in rows:
  si=S(r);d=(r[26]-ep).days
  if r[32]==1 and r[31]: cota[(d,si)]+=r[31]
  if not r[7]: continue
  k=f'{r[9]}|{r[12]}'
  if k not in pm:
    pm[k]=len(prods);tp=(r[4] or '');prods.append([str(r[9]).strip(),str(r[12]).strip(),str(r[7]).strip(),r[11],r[5],r[6],(r[21] or '').strip(),str(r[19] or '').strip(),tp,1 if ('CHINELO' in tp.upper() or str(r[7] or '').strip().upper().startswith(('CHINELO','CHINILO'))) else 0])
  pi=pm[k]
  if r[16]: est[(si,pi)]+=r[16]
  if r[16] and r[10]:
    if r[11] not in mi: mi[r[11]]=len(mks);mks.append(r[11])
    if r[5] not in gri: gri[r[5]]=len(grs);grs.append(r[5])
    for g,w in parts(r):
      kk=(si,mi[r[11]],gri[r[5]],str(r[10]).strip(),GI[g],prods[pi][9]);numE[kk]=numE.get(kk,0)+r[16]*w
  if r[26]>=CUT: continue
  v=r[14] or 0;q=r[15] or 0;c=v-(r[23] or 0)
  if not v and not q: continue
  if r[11] not in mi: mi[r[11]]=len(mks);mks.append(r[11])
  if r[5] not in gri: gri[r[5]]=len(grs);grs.append(r[5])
  for g,w in parts(r):
    gi=GI[g];a=agg.setdefault((d,si,pi,gi),[0.0,0.0,0.0]);a[0]+=q*w;a[1]+=v*w;a[2]+=c*w
    if r[10]:
      b=num.setdefault((d,si,mi[r[11]],gri[r[5]],str(r[10]).strip(),gi,prods[pi][9]),[0.0,0.0]);b[0]+=q*w;b[1]+=v*w
out={'lk':base64.b64encode(KEY).decode(),'v':4,'src':SRC,'gens':G,'stores':stores,'prods':prods,
 'rows':[[d,si,pi,round(a[0],3),round(a[1],2),round(a[2],2),gi] for (d,si,pi,gi),a in agg.items()],
 'est':[[si,pi,round(q)] for (si,pi),q in est.items() if q],
 'cota':[[d,si,round(v,2)] for (d,si),v in cota.items()],
 'num':{'mk':mks,'gr':grs,'rows':[[d,si,m,g,t,round(b[0],3),round(b[1],2),gi,ch] for (d,si,m,g,t,gi,ch),b in num.items()],'est':[[si,m,g,t,round(q,3),gi,ch] for (si,m,g,t,gi,ch),q in numE.items() if q]}}
out['cota_q'] = cota_q
raw = json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode()
gz = gzip.compress(raw, 9); salt = SALT; iv = os.urandom(12)
key = _ck
ct = AESGCM(key).encrypt(iv, gz, None); B = lambda x: base64.b64encode(x).decode()
json.dump({'v': 4, 'gz': 1, 'it': 250000, 'salt': B(salt), 'iv': B(iv), 'ct': B(ct)}, open('base.enc.json', 'w'))
print('base.enc.json gravado:', len(out['rows']), 'linhas de venda,', len(out['stores']), 'lojas,', len(out['prods']), 'produtos')
