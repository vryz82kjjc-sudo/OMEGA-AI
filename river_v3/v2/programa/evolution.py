import sys

if __name__ == "__main__" and sys.argv[1:] == ["--live"]:
    from live_cycle import run_evolution
    run_evolution()
    sys.exit(0)

# EVOLUTION v4: aprende y decide. Valida SIEMPRE con datos de la red del cliente. Nunca ve el test.
import json,sqlite3,gzip,io,csv,time
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
import numpy as np,lightgbm as lgb
ROOT=Path(__file__).resolve().parent
DB=ROOT/'evolution.sqlite'
MAX_FPR=0.001     # techo de falsas alarmas en la validacion del cliente (0,1 %)
MIN_GAIN=0.002    # mejora minima de acierto equilibrado para cambiar de campeon
# papeles de cada fila que envia RIO
LAB,CLIENT_TRAIN,CLIENT_VAL=0,1,2
def train(X,y):
 params=dict(objective='binary',learning_rate=0.05,num_leaves=63,seed=42,verbose=-1,deterministic=True)
 return lgb.train(params,lgb.Dataset(X,label=y),num_boost_round=500).model_to_string()  # API nativa: no necesita scikit-learn
def predict(model_str,X): return lgb.Booster(model_str=model_str).predict(X)
def metrics(y,p,t):
 z=p>=t;tp=int((z&(y==1)).sum());fn=int((~z&(y==1)).sum());fp=int((z&(y==0)).sum());tn=int((~z&(y==0)).sum())
 r=tp/max(1,tp+fn);f=fp/max(1,fp+tn);return dict(tp=tp,tn=tn,fp=fp,fn=fn,recall=r,fpr=f,balanced=(r+1-f)/2)
def threshold(p_normal,cap=MAX_FPR):
 s=np.sort(p_normal);return float(s[min(len(s)-1,int(np.ceil((1-cap)*len(s)))-1)]+1e-9)
def db():
 c=sqlite3.connect(DB)
 c.execute('CREATE TABLE IF NOT EXISTS champion (id INTEGER PRIMARY KEY, client TEXT, created REAL, features TEXT, model TEXT, t REAL, origin TEXT)')
 c.execute('CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, client TEXT, created REAL, report TEXT)')
 return c
def champion(client):
 with db() as c: r=c.execute('SELECT model,features,origin FROM champion WHERE client=? ORDER BY id DESC LIMIT 1',(client,)).fetchone()
 return dict(model=r[0],features=json.loads(r[1]),origin=r[2]) if r else None
def learn(client,features,X,y,role):
 lab,ctr,cva=role==LAB,role==CLIENT_TRAIN,role==CLIENT_VAL
 if cva.sum()==0 or (y[cva]==0).sum()<100: raise ValueError('hace falta trafico normal del cliente para validar')
 champ=champion(client)
 if champ is None or champ['features']!=features:
  champ=dict(model=train(X[lab],y[lab]),features=features,origin='laboratorio')  # sin campeon: el modelo de laboratorio
 cand=dict(model=train(X[lab|ctr],y[lab|ctr]),features=features,origin='calibrado con la red del cliente')
 Xv,yv=X[cva],y[cva];res={}
 for name,m in (('champion',champ),('candidate',cand)):
  p=predict(m['model'],Xv);m['t']=threshold(p[yv==0]);res[name]=metrics(yv,p,m['t'])
 promote=res['candidate']['balanced']>=res['champion']['balanced']+MIN_GAIN and res['candidate']['fpr']<=MAX_FPR
 sel=cand if promote else champ
 rep=dict(client=client,promotion=promote,champion_origin=champ['origin'],max_fpr=MAX_FPR,validacion_cliente=res,
          n=dict(laboratorio=int(lab.sum()),cliente_entrena=int(ctr.sum()),cliente_ataques_entrena=int(y[ctr].sum()),cliente_valida=int(cva.sum())))
 with db() as c:
  c.execute('INSERT INTO decisions(client,created,report) VALUES (?,?,?)',(client,time.time(),json.dumps(rep)))
  if promote or champ['origin']=='laboratorio' and champion(client) is None:
   c.execute('INSERT INTO champion(client,created,features,model,t,origin) VALUES (?,?,?,?,?,?)',(client,time.time(),json.dumps(features),sel['model'],sel['t'],sel['origin']))
 return dict(rep,selected=dict(model=sel['model'],t=sel['t'],origin=sel['origin']),champion_model=dict(model=champ['model'],t=champ['t'],origin=champ['origin']))
def parse(body):
 r=list(csv.reader(io.StringIO(gzip.decompress(body).decode())));meta=json.loads(r[0][0]);a=np.array(r[1:],dtype=float)
 return meta,a[:,:-2],a[:,-2].astype(int),a[:,-1].astype(int)
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def do_POST(self):
  try:
   n=int(self.headers['Content-Length'])
   if not 0<n<80000000: raise ValueError('size')
   meta,X,y,role=parse(self.rfile.read(n));out=learn(str(meta['client'])[:64],meta['features'],X,y,role);out['service']='evolution'
   body=gzip.compress(json.dumps(out).encode());self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
   c,k=out['validacion_cliente']['champion'],out['validacion_cliente']['candidate']
   print('EVOLUTION [%s] campeon (%s) bal %.3f fpr %.4f | aspirante calibrado bal %.3f fpr %.4f -> %s'%(out['client'],out['champion_origin'],c['balanced'],c['fpr'],k['balanced'],k['fpr'],'PROMOCIONA' if out['promotion'] else 'SE MANTIENE EL CAMPEON'),flush=True)
  except Exception as ex: print('EVOLUTION error',repr(ex),flush=True);self.send_error(400)
if __name__=='__main__':
 print('EVOLUTION listo en localhost:8080',flush=True);HTTPServer(('127.0.0.1',8080),Handler).serve_forever()
