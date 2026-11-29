import sys

if __name__ == "__main__" and sys.argv[1:] == ["--inline"]:
    from inline_gateway import serve_gateway
    serve_gateway()
    sys.exit(0)

if __name__ == "__main__" and sys.argv[1:] == ["--live"]:
    from live_cycle import run_river
    run_river()
    sys.exit(0)

# RIO v4: prepara datos de laboratorio + datos de la red del cliente, pide a EVOLUTION que calibre
# y comprueba ANTES (modelo de laboratorio) y DESPUES (modelo calibrado) con trafico del cliente nunca visto.
import urllib.request,urllib.error,csv,io,json,gzip,time,sys
from pathlib import Path
import numpy as np
from evolution import predict,metrics
ROOT=Path(__file__).resolve().parent;DATA=ROOT/'datos'
GH='https://raw.githubusercontent.com/'
LAB_URL=GH+'r-dube/CICIDS/HEAD/MachineLearningCVE/processed/bal-cicids2017.csv'   # CIC-IDS2017, laboratorio
SIM_URL=GH+'ns7523/Threat-Detection-in-IoT/HEAD/Datasets/cic2018_proc.csv'         # CIC-IDS2018, cliente simulado
CLIENT=sys.argv[1] if len(sys.argv)>1 else 'cliente_simulado_cic2018'
XMAP={'X1': 'Destination Port', 'X2': 'Flow Duration', 'X3': 'Total Fwd Packets', 'X4': 'Total Backward Packets', 'X5': 'Total Length of Fwd Packets', 'X6': 'Total Length of Bwd Packets', 'X7': 'Fwd Packet Length Max', 'X8': 'Fwd Packet Length Min', 'X9': 'Fwd Packet Length Mean', 'X10': 'Fwd Packet Length Std', 'X11': 'Bwd Packet Length Max', 'X12': 'Bwd Packet Length Min', 'X13': 'Bwd Packet Length Mean', 'X14': 'Bwd Packet Length Std', 'X15': 'Flow Bytes/s', 'X16': 'Flow Packets/s', 'X17': 'Flow IAT Mean', 'X18': 'Flow IAT Std', 'X19': 'Flow IAT Max', 'X20': 'Flow IAT Min', 'X21': 'Fwd IAT Total', 'X22': 'Fwd IAT Mean', 'X23': 'Fwd IAT Std', 'X24': 'Fwd IAT Max', 'X25': 'Fwd IAT Min', 'X26': 'Bwd IAT Total', 'X27': 'Bwd IAT Mean', 'X28': 'Bwd IAT Std', 'X29': 'Bwd IAT Max', 'X30': 'Bwd IAT Min', 'X31': 'Fwd PSH Flags', 'X32': 'Bwd PSH Flags', 'X33': 'Fwd URG Flags', 'X34': 'Bwd URG Flags', 'X35': 'Fwd Header Length', 'X36': 'Bwd Header Length', 'X37': 'Fwd Packets/s', 'X38': 'Bwd Packets/s', 'X39': 'Min Packet Length', 'X40': 'Max Packet Length', 'X41': 'Packet Length Mean', 'X42': 'Packet Length Std', 'X43': 'Packet Length Variance', 'X44': 'FIN Flag Count', 'X45': 'SYN Flag Count', 'X46': 'RST Flag Count', 'X47': 'PSH Flag Count', 'X48': 'ACK Flag Count', 'X49': 'URG Flag Count', 'X50': 'CWE Flag Count', 'X51': 'ECE Flag Count', 'X52': 'Down/Up Ratio', 'X53': 'Average Packet Size', 'X54': 'Avg Fwd Segment Size', 'X55': 'Avg Bwd Segment Size', 'X56': 'Fwd Header Length.1', 'X57': 'Fwd Avg Bytes/Bulk', 'X58': 'Fwd Avg Packets/Bulk', 'X59': 'Fwd Avg Bulk Rate', 'X60': 'Bwd Avg Bytes/Bulk', 'X61': 'Bwd Avg Packets/Bulk', 'X62': 'Bwd Avg Bulk Rate', 'X63': 'Subflow Fwd Packets', 'X64': 'Subflow Fwd Bytes', 'X65': 'Subflow Bwd Packets', 'X66': 'Subflow Bwd Bytes', 'X67': 'Init_Win_bytes_forward', 'X68': 'Init_Win_bytes_backward', 'X69': 'act_data_pkt_fwd', 'X70': 'min_seg_size_forward', 'X71': 'Active Mean', 'X72': 'Active Std', 'X73': 'Active Max', 'X74': 'Active Min', 'X75': 'Idle Mean', 'X76': 'Idle Std', 'X77': 'Idle Max', 'X78': 'Idle Min'}
ABBR={'Tot Fwd Pkts': 'Total Fwd Packets', 'Tot Bwd Pkts': 'Total Backward Packets', 'TotLen Fwd Pkts': 'Total Length of Fwd Packets', 'TotLen Bwd Pkts': 'Total Length of Bwd Packets', 'Fwd Pkt Len Max': 'Fwd Packet Length Max', 'Fwd Pkt Len Min': 'Fwd Packet Length Min', 'Fwd Pkt Len Mean': 'Fwd Packet Length Mean', 'Fwd Pkt Len Std': 'Fwd Packet Length Std', 'Bwd Pkt Len Max': 'Bwd Packet Length Max', 'Bwd Pkt Len Min': 'Bwd Packet Length Min', 'Bwd Pkt Len Mean': 'Bwd Packet Length Mean', 'Bwd Pkt Len Std': 'Bwd Packet Length Std', 'Flow Byts/s': 'Flow Bytes/s', 'Flow Pkts/s': 'Flow Packets/s', 'Fwd IAT Tot': 'Fwd IAT Total', 'Bwd IAT Tot': 'Bwd IAT Total', 'Fwd Header Len': 'Fwd Header Length', 'Bwd Header Len': 'Bwd Header Length', 'Pkt Len Min': 'Min Packet Length', 'Pkt Len Max': 'Max Packet Length', 'Pkt Len Mean': 'Packet Length Mean', 'Pkt Len Std': 'Packet Length Std', 'Pkt Len Var': 'Packet Length Variance', 'FIN Flag Cnt': 'FIN Flag Count', 'SYN Flag Cnt': 'SYN Flag Count', 'RST Flag Cnt': 'RST Flag Count', 'ACK Flag Cnt': 'ACK Flag Count', 'PSH Flag Cnt': 'PSH Flag Count', 'Pkt Size Avg': 'Average Packet Size', 'Fwd Seg Size Avg': 'Avg Fwd Segment Size', 'Bwd Seg Size Avg': 'Avg Bwd Segment Size', 'Init Bwd Win Byts': 'Init_Win_bytes_backward', 'Init Fwd Win Byts': 'Init_Win_bytes_forward', 'Fwd Act Data Pkts': 'act_data_pkt_fwd', 'Subflow Fwd Byts': 'Subflow Fwd Bytes', 'Subflow Bwd Byts': 'Subflow Bwd Bytes', 'Dst Port': 'Destination Port'}
def canon(c): c=c.strip().lstrip('﻿');return ABBR.get(c,c)
def download(url,name):
 DATA.mkdir(exist_ok=True);f=DATA/name
 if not f.exists():
  print('Descargando',name,'...',flush=True)
  with urllib.request.urlopen(url,timeout=180) as r: raw=r.read(60000001)
  if len(raw)>60000000: raise ValueError('archivo demasiado grande')
  f.write_bytes(raw)
 return f
def read(path,label_col=None,rename=None):
 rows=list(csv.reader(open(path,encoding='utf-8-sig')));head=[h.strip() for h in rows[0]]
 names=[canon(rename.get(h,h)) if rename else canon(h) for h in head]
 li=next((i for i,h in enumerate(head) if label_col and h.lower()==label_col.lower()),None)
 if label_col and li is None: raise ValueError('falta la columna %s en %s'%(label_col,path.name))
 return names,li,rows[1:]
def table(names,li,rows,features,label=None):
 idx=[names.index(f) for f in features];X,y,seen=[],[],set()
 for r in rows:
  try: v=[float(r[i]) for i in idx]
  except ValueError: continue
  v=[0.0 if (x!=x or abs(x)==float('inf')) else x for x in v];lab=label if label is not None else int(float(r[li])>0)
  k=tuple(v)+(lab,)
  if k in seen: continue  # sin duplicados
  seen.add(k);X.append(v);y.append(lab)
 return np.array(X),np.array(y)
if __name__=='__main__':
 ln,ll,lr=read(download(LAB_URL,'laboratorio_cic2017.csv'),'YY',XMAP)
 real=DATA/'cliente_normal.csv'
 if real.exists():
  for k in ('cliente_normal.csv','cliente_ataques.csv'): print(' encontrado' if (DATA/k).exists() else ' NO encontrado',k,flush=True)
  # trafico REAL del cliente, formato CICFlowMeter
  CLIENT=CLIENT if len(sys.argv)>1 else 'cliente_real';cn,cl,cr=read(real)
  feats=[f for f in ln if f in cn and f not in ('Destination Port','YY','Label')]
  Xn,yn=table(cn,cl,cr,feats,0);att=DATA/'cliente_ataques.csv'
  if att.exists(): an,al,ar=read(att);Xa,ya=table(an,al,ar,feats,1)
  else: Xa,ya=np.zeros((0,len(feats))),np.zeros(0,int);print(' AVISO: sin cliente_ataques.csv no se puede medir la deteccion en su red; solo las falsas alarmas.',flush=True)
  Xc,yc=np.vstack([Xn,Xa]),np.r_[yn,ya];print('Usando trafico REAL del cliente de la carpeta datos/',flush=True)
 else:
  cn,cl,cr=read(download(SIM_URL,'cliente_cic2018.csv'),'Label');cn=[canon(c) for c in cn]
  feats=[f for f in ln if f in cn and f not in ('Destination Port','YY','Label')]
  Xc,yc=table(cn,cl,cr,feats)
 Xl,yl=table(ln,ll,lr,feats)
 # reparto del cliente: normal 40 % entrena / 20 % valida / 40 % test; ataques 2 % entrena / 1 % valida / 97 % test
 g=np.random.default_rng(42);role=np.full(len(yc),3)
 for k,(a,b) in ((0,(.4,.6)),(1,(.02,.03))):
  i=g.permutation(np.flatnonzero(yc==k));role[i[:int(a*len(i))]]=1;role[i[int(a*len(i)):int(b*len(i))]]=2
 te=role==3
 print('DATOS  laboratorio %d flujos | cliente: entrena %d (%d ataques), valida %d, test %d (%d ataques) | %d variables'%(len(yl),(role==1).sum(),yc[role==1].sum(),(role==2).sum(),te.sum(),yc[te].sum(),len(feats)),flush=True)
 send=np.column_stack([np.vstack([Xl,Xc[~te]]),np.r_[yl,yc[~te]],np.r_[np.zeros(len(yl),int),role[~te]]])
 buf=io.StringIO();w=csv.writer(buf);w.writerow([json.dumps(dict(client=CLIENT,features=feats))]);w.writerows(send.tolist())
 req=urllib.request.Request('http://127.0.0.1:8080',data=gzip.compress(buf.getvalue().encode()),headers={'Content-Type':'application/gzip'})
 print('Calibrando en EVOLUTION (1-3 minutos)...',flush=True)
 for i in range(12):
  try:
   with urllib.request.urlopen(req,timeout=900) as f: out=json.loads(gzip.decompress(f.read()))
   break
  except urllib.error.HTTPError as ex: sys.exit('EVOLUTION devolvio un error (%s). Mira el mensaje "EVOLUTION error" de arriba.'%ex.code)
  except Exception:
   if i==11: raise
   time.sleep(3)
 if out.get('service')!='evolution': raise RuntimeError('El puerto 8080 no responde como EVOLUTION')
 Xt,yt=Xc[te],yc[te];res={}
 for k in ('champion_model','selected'):
  m=out[k];res[k]=metrics(yt,predict(m['model'],Xt),m['t'])
 Path(__file__).with_name('resultado.json').write_text(json.dumps(dict(cliente=CLIENT,decision={k:v for k,v in out.items() if k not in ('selected','champion_model')},
  test_cliente=dict(antes=dict(origen=out['champion_model']['origin'],**res['champion_model']),despues=dict(origen=out['selected']['origin'],**res['selected']))),indent=2,ensure_ascii=False))
 a,d=res['champion_model'],res['selected'];flows=1_000_000
 print('\nRESUMEN  cliente: %s  (test: %d flujos de su red nunca vistos)'%(CLIENT,te.sum()))
 print(' Decision:',('PROMOCIONA el modelo calibrado' if out['promotion'] else 'se mantiene el campeon (%s)'%out['champion_origin']))
 short=lambda o:'laboratorio' if o=='laboratorio' else 'calibrado'
 print(' '*22+('ANTES (%s)'%short(out['champion_model']['origin'])).ljust(21)+'DESPUES (%s)'%short(out['selected']['origin']))
 print(' Acierto equilibrado:  %6.1f%%              %6.1f%%'%(100*a['balanced'],100*d['balanced']))
 print(' Ataques detectados:   %6.1f%%              %6.1f%%'%(100*a['recall'],100*d['recall']))
 print(' Falsas alarmas:       %6.2f%%              %6.2f%%'%(100*a['fpr'],100*d['fpr']))
 print(' Avisos falsos/dia*:   %7d              %7d'%(round(a['fpr']*flows),round(d['fpr']*flows)))
 print(' * si la red genera 1 millon de flujos normales al dia')
 print(' Detalle en resultado.json; campeon e historial por cliente en evolution.sqlite')
